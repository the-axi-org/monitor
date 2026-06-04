from __future__ import annotations

import asyncio
import logging
from enum import Enum
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)


class Severity(str, Enum):
    NORMAL = "default"
    HIGH = "high"


class Notifier(Protocol):
    async def send(self, title: str, body: str, severity: Severity) -> None: ...

    async def aclose(self) -> None: ...


class NullNotifier:
    async def send(self, title: str, body: str, severity: Severity) -> None:
        return None

    async def aclose(self) -> None:
        return None


class DesktopBackend:
    def __init__(self, app_name: str = "url-monitor") -> None:
        from desktop_notifier import DesktopNotifier as _DN

        self._dn = _DN(app_name=app_name)
        self._failed_once = False

    async def send(self, title: str, body: str, severity: Severity) -> None:
        try:
            await self._dn.send(title=title, message=body)
        except (Exception, asyncio.CancelledError) as exc:
            if not self._failed_once:
                logger.warning(
                    "Desktop notifications unavailable (will stay silent for the rest of this session): %s",
                    exc,
                )
                self._failed_once = True
            else:
                logger.debug("Desktop notification failed: %s", exc)

    async def aclose(self) -> None:
        return None


class MacOSNotifier:
    """macOS notification backend via osascript — no code signing required."""

    async def send(self, title: str, body: str, severity: Severity) -> None:
        import json as _json

        script = f"display notification {_json.dumps(body)} with title {_json.dumps(title)}"
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            script,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()

    async def aclose(self) -> None:
        return None


class NtfyBackend:
    def __init__(
        self,
        client: httpx.AsyncClient,
        server: str,
        topic: str,
        default_priority: str = "default",
        token: str | None = None,
    ) -> None:
        self._client = client
        self._server = server.rstrip("/")
        self._topic = topic
        self._default_priority = default_priority
        self._token = token
        self._failed_once = False

    async def send(self, title: str, body: str, severity: Severity) -> None:
        priority = "high" if severity is Severity.HIGH else self._default_priority
        headers = {
            "Title": title,
            "Priority": priority,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        url = f"{self._server}/{self._topic}"
        try:
            response = await self._client.post(
                url,
                content=body.encode("utf-8"),
                headers=headers,
                timeout=10.0,
            )
            response.raise_for_status()
            self._failed_once = False
        except Exception as exc:
            if not self._failed_once:
                logger.warning(
                    "ntfy notification to %s failed (will keep trying silently): %s",
                    url,
                    exc,
                )
                self._failed_once = True
            else:
                logger.debug("ntfy notification failed: %s", exc)


class CompositeNotifier:
    def __init__(self, backends: list[Notifier]) -> None:
        self._backends = backends

    async def send(self, title: str, body: str, severity: Severity) -> None:
        if not self._backends:
            return
        await asyncio.gather(
            *(b.send(title, body, severity) for b in self._backends),
            return_exceptions=True,
        )

    async def aclose(self) -> None:
        for backend in self._backends:
            close = getattr(backend, "aclose", None)
            if close is not None:
                try:
                    await close()
                except Exception:
                    pass
