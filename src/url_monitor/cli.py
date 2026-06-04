from __future__ import annotations

import asyncio
import logging
import logging.handlers
import signal
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import httpx
import typer

from url_monitor import __version__
from url_monitor.checker import Checker, parse_status_spec
from url_monitor.format import format_duration, format_timestamp, parse_duration
from url_monitor.monitor import Monitor, MonitorConfig
from url_monitor.notifier import (
    CompositeNotifier,
    DesktopBackend,
    MacOSNotifier,
    NtfyBackend,
    NullNotifier,
)
from url_monitor.state import Stats

app = typer.Typer(
    add_completion=True,
    help="Poll a URL and send desktop and/or ntfy.sh notifications on downtime.",
    rich_markup_mode=None,
)

VALID_PRIORITIES = {"min", "low", "default", "high", "urgent", "max"}

_HTTP_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
_NOTIFY_CHANNELS = ["desktop", "phone", "desktop,phone", "none"]
_DURATION_SUGGESTIONS = ["5s", "10s", "30s", "1m", "2m", "5m", "10m", "30m", "1h"]


def _complete_method(incomplete: str) -> list[str]:
    return [m for m in _HTTP_METHODS if m.startswith(incomplete.upper())]


def _complete_notify(incomplete: str) -> list[str]:
    return [c for c in _NOTIFY_CHANNELS if c.startswith(incomplete.lower())]


def _complete_priority(incomplete: str) -> list[str]:
    return [p for p in sorted(VALID_PRIORITIES) if p.startswith(incomplete.lower())]


def _complete_duration(incomplete: str) -> list[str]:
    return [d for d in _DURATION_SUGGESTIONS if d.startswith(incomplete)]


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"url-monitor {__version__}")
        raise typer.Exit()


def _parse_headers(values: list[str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for raw in values:
        if ":" not in raw:
            raise typer.BadParameter(
                f"Header must be 'Key: Value', got {raw!r}"
            )
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            raise typer.BadParameter(f"Empty header name in {raw!r}")
        headers[key] = value
    return headers


def _parse_json_fields(values: list[str]) -> list[tuple[str, list[str]]]:
    result: list[tuple[str, list[str]]] = []
    for raw in values:
        if "=" in raw:
            label, _, path_str = raw.partition("=")
            if not label:
                raise typer.BadParameter(f"Empty label in --json-field {raw!r}")
        else:
            path_str = raw
            label = ""
        segments = path_str.split(".")
        if not label:
            label = segments[-1] if segments else ""
        if not label:
            raise typer.BadParameter(f"Empty label in --json-field {raw!r}")
        for seg in segments:
            if not seg:
                raise typer.BadParameter(
                    f"Empty path segment in --json-field {raw!r}"
                )
        result.append((label, segments))
    return result


def _parse_channels(value: str) -> set[str]:
    parts = {p.strip().lower() for p in value.split(",") if p.strip()}
    valid = {"desktop", "phone", "none"}
    unknown = parts - valid
    if unknown:
        raise typer.BadParameter(
            f"Unknown notify channel(s): {', '.join(sorted(unknown))}. "
            f"Choose from: desktop, phone, none."
        )
    if "none" in parts and len(parts) > 1:
        raise typer.BadParameter("'none' cannot be combined with other channels.")
    return parts


def _validate_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise typer.BadParameter(
            f"URL must use http:// or https:// (got {url!r})"
        )
    if not parsed.hostname:
        raise typer.BadParameter(f"URL is missing a hostname: {url!r}")
    return url


def _print_summary(stats: Stats, current_state: str) -> None:
    started = stats.started_at
    elapsed = (
        format_duration(datetime.now(started.tzinfo) - started)
        if started
        else "n/a"
    )
    uptime = stats.uptime_pct()
    uptime_str = f"{uptime:.2f}%" if uptime is not None else "n/a"
    longest = format_duration(stats.longest_downtime) if stats.longest_downtime else "0s"
    total_down = format_duration(stats.total_downtime) if stats.total_downtime else "0s"
    typer.echo("")
    typer.echo("Session summary:")
    typer.echo(f"  Ran for:        {elapsed}")
    typer.echo(f"  Polls:          {stats.polls} ({stats.successes} ok, {stats.failures} failed)")
    typer.echo(f"  Outages:        {stats.outages}")
    typer.echo(f"  Total downtime: {total_down}")
    typer.echo(f"  Longest outage: {longest}")
    typer.echo(f"  Uptime:         {uptime_str}")
    typer.echo(f"  Final state:    {current_state}")


@app.command()
def main(
    url: str = typer.Argument(..., help="URL to poll, e.g. https://example.com"),
    interval: str = typer.Option(
        "30s", "--interval", "-i", help="Poll interval (e.g. 30s, 1m, 1h).",
        autocompletion=_complete_duration,
    ),
    timeout: str = typer.Option(
        "10s", "--timeout", "-t", help="Per-request timeout.",
        autocompletion=_complete_duration,
    ),
    down_after: str = typer.Option(
        "5m",
        "--down-after",
        "-d",
        help="Continuous-downtime threshold for the escalation notification.",
        autocompletion=_complete_duration,
    ),
    repeat_escalation: str = typer.Option(
        "0",
        "--repeat-escalation",
        "-D",
        help="If non-zero, re-send escalation every N (e.g. 10m). 0 disables.",
        autocompletion=_complete_duration,
    ),
    repeat_up: str = typer.Option(
        "0",
        "--repeat-up",
        "-U",
        help="If non-zero, re-send UP notification every N while service stays up (e.g. 10m). 0 disables.",
        autocompletion=_complete_duration,
    ),
    method: str = typer.Option(
        "GET", "--method", "-X", help="HTTP method (GET, HEAD, ...).",
        autocompletion=_complete_method,
    ),
    accept_status: str = typer.Option(
        "200-399",
        "--accept-status",
        "-s",
        help="Comma-separated status codes/ranges treated as UP, e.g. '200,204,301-302'.",
    ),
    failures_to_down: int = typer.Option(
        2,
        "--failures-to-down",
        "-F",
        min=1,
        help="Consecutive failures before declaring DOWN.",
    ),
    successes_to_up: int = typer.Option(
        1,
        "--successes-to-up",
        "-S",
        min=1,
        help="Consecutive successes before declaring UP.",
    ),
    user_agent: str = typer.Option(
        f"url-monitor/{__version__}",
        "--user-agent",
        "-a",
        help="User-Agent header.",
    ),
    headers: list[str] = typer.Option(
        [],
        "--header",
        "-H",
        help="Extra request header, 'Key: Value'. Repeatable.",
    ),
    json_fields: list[str] = typer.Option(
        [],
        "--json-field",
        "-j",
        help=(
            "Extract a JSON field from the response body. "
            "SPEC: path.to.key or label=path.to.key. Repeatable."
        ),
    ),
    insecure: bool = typer.Option(
        False, "--insecure", "-I", help="Disable TLS verification."
    ),
    notify: str = typer.Option(
        "desktop",
        "--notify",
        "-n",
        help="Channels: 'desktop', 'phone', 'desktop,phone', or 'none'.",
        autocompletion=_complete_notify,
    ),
    ntfy_topic: Optional[str] = typer.Option(
        None, "--ntfy-topic", "-T", help="ntfy topic (required when --notify includes 'phone')."
    ),
    ntfy_server: str = typer.Option(
        "https://ntfy.sh",
        "--ntfy-server",
        "-N",
        help="ntfy server base URL (override for self-hosted).",
    ),
    ntfy_priority: str = typer.Option(
        "default",
        "--ntfy-priority",
        "-P",
        help="Default ntfy priority for non-critical notifications. "
        "min/low/default/high/urgent/max.",
        autocompletion=_complete_priority,
    ),
    ntfy_token: Optional[str] = typer.Option(
        None,
        "--ntfy-token",
        "-A",
        help="Bearer token for self-hosted ntfy with auth.",
    ),
    quiet: bool = typer.Option(
        False, "--quiet", "-q", help="Suppress console output (notifications still fire)."
    ),
    log_file: Optional[Path] = typer.Option(
        None,
        "--log-file",
        "-l",
        help="Append log events to this file (rotates at 5 MB, keeps 3 backups).",
    ),
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        "-v",
        callback=_version_callback,
        is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    _validate_url(url)
    try:
        interval_s = parse_duration(interval)
        timeout_s = parse_duration(timeout)
        down_after_s = parse_duration(down_after)
        repeat_s = parse_duration(repeat_escalation)
        repeat_up_s = parse_duration(repeat_up)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if interval_s <= 0:
        raise typer.BadParameter("--interval must be > 0")
    if timeout_s <= 0:
        raise typer.BadParameter("--timeout must be > 0")
    if down_after_s < 0:
        raise typer.BadParameter("--down-after must be >= 0")

    try:
        accepted_statuses = parse_status_spec(accept_status)
    except ValueError as exc:
        raise typer.BadParameter(f"--accept-status: {exc}") from exc

    extra_headers = _parse_headers(headers)
    parsed_json_fields = _parse_json_fields(json_fields)
    channels = _parse_channels(notify)

    if "phone" in channels and not ntfy_topic:
        raise typer.BadParameter(
            "--ntfy-topic is required when --notify includes 'phone'."
        )
    if ntfy_priority.lower() not in VALID_PRIORITIES:
        raise typer.BadParameter(
            f"--ntfy-priority must be one of {sorted(VALID_PRIORITIES)}."
        )

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    if method.upper() == "HEAD" and parsed_json_fields:
        logging.getLogger(__name__).warning(
            "--json-field has no effect with --method HEAD (no response body)"
        )
    if log_file:
        log_path = log_file.expanduser()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setLevel(logging.INFO)
        fh.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        logging.getLogger().addHandler(fh)

    try:
        asyncio.run(
            _run(
                url=url,
                interval_s=interval_s,
                timeout_s=timeout_s,
                down_after_s=down_after_s,
                repeat_s=repeat_s,
                repeat_up_s=repeat_up_s,
                method=method,
                accepted_statuses=accepted_statuses,
                failures_to_down=failures_to_down,
                successes_to_up=successes_to_up,
                user_agent=user_agent,
                extra_headers=extra_headers,
                insecure=insecure,
                channels=channels,
                ntfy_topic=ntfy_topic,
                ntfy_server=ntfy_server,
                ntfy_priority=ntfy_priority.lower(),
                ntfy_token=ntfy_token,
                quiet=quiet,
                json_fields=parsed_json_fields,
            )
        )
    except KeyboardInterrupt:
        pass


async def _run(
    *,
    url: str,
    interval_s: float,
    timeout_s: float,
    down_after_s: float,
    repeat_s: float,
    repeat_up_s: float,
    method: str,
    accepted_statuses: set[int],
    failures_to_down: int,
    successes_to_up: int,
    user_agent: str,
    extra_headers: dict[str, str],
    insecure: bool,
    channels: set[str],
    ntfy_topic: Optional[str],
    ntfy_server: str,
    ntfy_priority: str,
    ntfy_token: Optional[str],
    quiet: bool,
    json_fields: list[tuple[str, list[str]]],
) -> None:
    request_headers = {"User-Agent": user_agent, **extra_headers}
    monitor_client = httpx.AsyncClient(
        verify=not insecure,
        follow_redirects=True,
        headers=request_headers,
    )
    notification_client = httpx.AsyncClient()

    backends = []
    if "desktop" in channels:
        try:
            if sys.platform == "darwin":
                backends.append(MacOSNotifier())
            else:
                backends.append(DesktopBackend(app_name="url-monitor"))
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Failed to initialize desktop notifications: %s", exc
            )
    if "phone" in channels:
        assert ntfy_topic is not None
        backends.append(
            NtfyBackend(
                client=notification_client,
                server=ntfy_server,
                topic=ntfy_topic,
                default_priority=ntfy_priority,
                token=ntfy_token,
            )
        )

    notifier = CompositeNotifier(backends) if backends else NullNotifier()

    shutdown = asyncio.Event()
    _install_signal_handlers(shutdown)

    checker = Checker(
        client=monitor_client,
        url=url,
        method=method,
        accepted_statuses=accepted_statuses,
        timeout=timeout_s,
        json_fields=json_fields,
    )
    config = MonitorConfig(
        url=url,
        interval=interval_s,
        down_after=down_after_s,
        repeat_escalation=repeat_s,
        repeat_up=repeat_up_s,
        failures_to_down=failures_to_down,
        successes_to_up=successes_to_up,
        quiet=quiet,
    )
    monitor = Monitor(config=config, checker=checker, notifier=notifier, shutdown=shutdown)

    if not quiet:
        typer.echo(
            f"url-monitor {__version__} polling {url} every "
            f"{format_duration(timedelta(seconds=interval_s))} "
            f"(channels: {','.join(sorted(channels))}). Ctrl+C to stop."
        )

    try:
        await monitor.run()
    finally:
        pending = list(monitor.inflight_notifications)
        if pending:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True),
                    timeout=5.0,
                )
            except asyncio.TimeoutError:
                pass
        try:
            await notifier.aclose()
        except Exception:
            pass
        await notification_client.aclose()
        await monitor_client.aclose()
        _print_summary(monitor.snapshot_stats(), monitor.state.value)


def _install_signal_handlers(event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()

    def _set() -> None:
        if not event.is_set():
            typer.echo("\nShutdown requested, cleaning up...")
        event.set()

    if sys.platform == "win32":
        signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(_set))
        try:
            signal.signal(signal.SIGBREAK, lambda *_: loop.call_soon_threadsafe(_set))  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    else:
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _set)
            except NotImplementedError:
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(_set))


if __name__ == "__main__":
    app()
