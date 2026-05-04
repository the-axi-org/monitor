from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from urllib.parse import urlparse

from url_monitor.checker import Checker
from url_monitor.format import format_duration, format_timestamp
from url_monitor.notifier import Notifier, Severity
from url_monitor.state import Outage, Result, State, Stats

logger = logging.getLogger(__name__)


def _format_extracted(extracted: dict[str, str]) -> str:
    if not extracted:
        return ""
    return "\n" + "\n".join(f"{k}: {v}" for k, v in extracted.items())


@dataclass
class MonitorConfig:
    url: str
    interval: float
    down_after: float
    repeat_escalation: float
    repeat_up: float
    failures_to_down: int
    successes_to_up: int
    quiet: bool


class Monitor:
    def __init__(
        self,
        config: MonitorConfig,
        checker: Checker,
        notifier: Notifier,
        shutdown: asyncio.Event,
    ) -> None:
        self._config = config
        self._checker = checker
        self._notifier = notifier
        self._shutdown = shutdown

        self._state: State = State.UNKNOWN
        self._consecutive_fails = 0
        self._consecutive_successes = 0
        self._pending_first_failure_wall: datetime | None = None
        self._pending_first_failure_monotonic: float | None = None
        self._outage: Outage | None = None

        self._host = urlparse(config.url).hostname or config.url
        self.stats = Stats(started_at=self._now_wall())
        self._inflight: set[asyncio.Task[None]] = set()
        self._last_up_notify_monotonic: float | None = None

    @property
    def state(self) -> State:
        return self._state

    @property
    def inflight_notifications(self) -> set[asyncio.Task[None]]:
        return self._inflight

    def snapshot_stats(self) -> Stats:
        stats = replace(self.stats)
        if self._outage is not None:
            downtime = timedelta(
                seconds=time.monotonic() - self._outage.first_failure_monotonic
            )
            stats.record_outage(downtime)
        return stats

    async def run(self) -> None:
        config = self._config
        next_deadline = time.monotonic()
        while not self._shutdown.is_set():
            poll_started = time.monotonic()
            result = await self._checker.check()
            self.stats.polls += 1
            if result.ok:
                self.stats.successes += 1
            else:
                self.stats.failures += 1
            self._handle_result(result)

            if self._shutdown.is_set():
                break

            next_deadline = poll_started + config.interval
            remaining = next_deadline - time.monotonic()
            if remaining > 0:
                try:
                    await asyncio.wait_for(self._shutdown.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    pass

    def _handle_result(self, result: Result) -> None:
        if result.ok:
            self._on_success(result)
        else:
            self._on_failure(result)

        self._maybe_print_status(result)

        if self._state in (State.DOWN, State.DOWN_ESCALATED):
            self._maybe_escalate(result.extracted)
        elif self._state is State.UP:
            self._maybe_notify_up(result.extracted)

    def _on_success(self, result: Result) -> None:
        self._consecutive_fails = 0
        self._pending_first_failure_wall = None
        self._pending_first_failure_monotonic = None
        self._consecutive_successes += 1

        if self._state in (State.DOWN, State.DOWN_ESCALATED):
            if self._consecutive_successes >= self._config.successes_to_up:
                self._transition_to_up(result.extracted)
        elif self._state is State.UNKNOWN:
            self._state = State.UP

    def _on_failure(self, result: Result) -> None:
        self._consecutive_successes = 0
        self._consecutive_fails += 1

        if self._consecutive_fails == 1:
            self._pending_first_failure_wall = self._now_wall()
            self._pending_first_failure_monotonic = time.monotonic()

        if self._outage is not None:
            self._outage.last_reason = result.error or "unknown"

        if self._state in (State.UP, State.UNKNOWN):
            if self._consecutive_fails >= self._config.failures_to_down:
                self._transition_to_down(result)

    def _transition_to_down(self, result: Result) -> None:
        assert self._pending_first_failure_wall is not None
        assert self._pending_first_failure_monotonic is not None
        self._outage = Outage(
            first_failure_at=self._pending_first_failure_wall,
            first_failure_monotonic=self._pending_first_failure_monotonic,
            last_reason=result.error or "unknown",
        )
        self._last_up_notify_monotonic = None
        self._state = State.DOWN
        self._notify_down(self._outage, result.extracted)

    def _maybe_escalate(self, extracted: dict[str, str]) -> None:
        outage = self._outage
        if outage is None:
            return
        now_mono = time.monotonic()
        elapsed = now_mono - outage.first_failure_monotonic

        if (
            self._state is State.DOWN
            and elapsed >= self._config.down_after
        ):
            outage.escalated_at = self._now_wall()
            outage.escalated_monotonic = now_mono
            outage.last_repeat_monotonic = now_mono
            self._state = State.DOWN_ESCALATED
            self._notify_escalation(outage, elapsed, extracted)
            return

        if (
            self._state is State.DOWN_ESCALATED
            and self._config.repeat_escalation > 0
            and outage.last_repeat_monotonic is not None
            and (now_mono - outage.last_repeat_monotonic)
            >= self._config.repeat_escalation
        ):
            outage.last_repeat_monotonic = now_mono
            self._notify_escalation(outage, elapsed, extracted, repeat=True)

    def _transition_to_up(self, extracted: dict[str, str]) -> None:
        assert self._outage is not None
        outage = self._outage
        recovered_at = self._now_wall()
        downtime = timedelta(
            seconds=time.monotonic() - outage.first_failure_monotonic
        )
        self.stats.record_outage(downtime)
        self._notify_recovered(outage, recovered_at, downtime, extracted)
        self._last_up_notify_monotonic = time.monotonic()
        self._state = State.UP
        self._outage = None

    def _maybe_notify_up(self, extracted: dict[str, str]) -> None:
        if self._config.repeat_up <= 0:
            return
        now = time.monotonic()
        if (
            self._last_up_notify_monotonic is None
            or now - self._last_up_notify_monotonic >= self._config.repeat_up
        ):
            self._notify_up(extracted)
            self._last_up_notify_monotonic = now

    def _notify_up(self, extracted: dict[str, str]) -> None:
        title = f"URL UP: {self._host}"
        body = f"URL: {self._config.url}" + _format_extracted(extracted)
        self._dispatch(title, body, Severity.NORMAL)

    def _notify_down(self, outage: Outage, extracted: dict[str, str]) -> None:
        title = f"URL DOWN: {self._host}"
        body = (
            f"Down since {format_timestamp(outage.first_failure_at)}\n"
            f"Reason: {outage.last_reason}\n"
            f"URL: {self._config.url}"
            + _format_extracted(extracted)
        )
        self._dispatch(title, body, Severity.HIGH)

    def _notify_escalation(
        self, outage: Outage, elapsed_s: float, extracted: dict[str, str], repeat: bool = False
    ) -> None:
        elapsed = format_duration(timedelta(seconds=elapsed_s))
        prefix = "URL STILL DOWN"
        title = f"{prefix}: {self._host}"
        body = (
            f"Down since {format_timestamp(outage.first_failure_at)} "
            f"({elapsed} elapsed)\n"
            f"Last error: {outage.last_reason}\n"
            f"URL: {self._config.url}"
            + _format_extracted(extracted)
        )
        if repeat:
            body = f"[repeat] {body}"
        self._dispatch(title, body, Severity.HIGH)

    def _notify_recovered(
        self, outage: Outage, recovered_at: datetime, downtime: timedelta, extracted: dict[str, str]
    ) -> None:
        title = f"URL RECOVERED: {self._host}"
        body = (
            f"Was down since {format_timestamp(outage.first_failure_at)}\n"
            f"Total downtime: {format_duration(downtime)}\n"
            f"Recovered at: {format_timestamp(recovered_at)}"
            + _format_extracted(extracted)
        )
        self._dispatch(title, body, Severity.NORMAL)

    def _dispatch(self, title: str, body: str, severity: Severity) -> None:
        if not self._config.quiet:
            divider = "-" * 60
            print(f"\n{divider}\n{title}\n{body}\n{divider}", flush=True)
        log_level = logging.WARNING if severity is Severity.HIGH else logging.INFO
        logger.log(log_level, "%s | %s", title, body.replace("\n", " | "))
        task = asyncio.create_task(self._notifier.send(title, body, severity))
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)

    def _maybe_print_status(self, result: Result) -> None:
        if self._config.quiet:
            return
        ts = format_timestamp(self._now_wall())
        extracted_inline = (
            " | " + " ".join(f"{k}={v}" for k, v in result.extracted.items())
            if result.extracted
            else ""
        )
        status_part = f"status={result.status}" if result.status is not None else "status=unknown"
        if result.ok:
            line = (
                f"[{ts}] UP   {status_part} "
                f"latency={result.latency_ms:.0f}ms state={self._state.value}"
                + extracted_inline
            )
        else:
            line = (
                f"[{ts}] DOWN {status_part} "
                f"latency={result.latency_ms:.0f}ms state={self._state.value}"
                + extracted_inline
            )
        print(line, flush=True)

    def _now_wall(self) -> datetime:
        return datetime.now().astimezone()
