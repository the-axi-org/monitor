from __future__ import annotations

import ssl
import time
from collections.abc import Iterable, Sequence

import httpx

from url_monitor.state import Result

_MISSING = object()
_MAX_BODY_BYTES = 1 * 1024 * 1024
_MAX_VALUE_LEN = 200


def parse_status_spec(spec: str) -> set[int]:
    accepted: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo > hi:
                raise ValueError(f"Invalid status range {part!r}: low > high")
            accepted.update(range(lo, hi + 1))
        else:
            accepted.add(int(part))
    if not accepted:
        raise ValueError("No status codes specified")
    return accepted


class Checker:
    def __init__(
        self,
        client: httpx.AsyncClient,
        url: str,
        method: str,
        accepted_statuses: Iterable[int],
        timeout: float,
        json_fields: Sequence[tuple[str, list[str]]] = (),
    ) -> None:
        self._client = client
        self._url = url
        self._method = method.upper()
        self._accepted = set(accepted_statuses)
        self._timeout = timeout
        self._json_fields = json_fields

    async def check(self) -> Result:
        start = time.monotonic()
        try:
            response = await self._client.request(
                self._method, self._url, timeout=self._timeout
            )
        except httpx.ConnectTimeout:
            return self._fail(start, f"Connect timeout after {self._timeout:g}s")
        except httpx.ReadTimeout:
            return self._fail(start, f"Read timeout after {self._timeout:g}s")
        except httpx.PoolTimeout:
            return self._fail(start, f"Pool timeout after {self._timeout:g}s")
        except httpx.ConnectError as exc:
            return self._fail(start, f"Connection failed: {exc}")
        except httpx.TooManyRedirects as exc:
            return self._fail(start, f"Too many redirects: {exc}")
        except httpx.RemoteProtocolError as exc:
            return self._fail(start, f"Protocol error: {exc}")
        except ssl.SSLError as exc:
            return self._fail(start, f"SSL error: {exc}")
        except httpx.HTTPError as exc:
            return self._fail(start, f"HTTP error: {exc}")

        latency_ms = (time.monotonic() - start) * 1000
        extracted = self._extract(response)
        status = response.status_code
        if status in self._accepted:
            return Result(ok=True, status=status, error=None, latency_ms=latency_ms, extracted=extracted)
        return Result(
            ok=False,
            status=status,
            error=f"HTTP {status}",
            latency_ms=latency_ms,
            extracted=extracted,
        )

    def _extract(self, response: httpx.Response) -> dict[str, str]:
        if not self._json_fields:
            return {}
        if len(response.content) > _MAX_BODY_BYTES:
            return {}
        try:
            data = response.json()
        except Exception:
            return {}
        result: dict[str, str] = {}
        for label, path in self._json_fields:
            node: object = data
            for segment in path:
                if not isinstance(node, dict):
                    node = _MISSING
                    break
                node = node.get(segment, _MISSING)
                if node is _MISSING:
                    break
            if node is _MISSING:
                continue
            value = str(node)
            if len(value) > _MAX_VALUE_LEN:
                value = value[:_MAX_VALUE_LEN] + "…"
            result[label] = value
        return result

    def _fail(self, start: float, message: str) -> Result:
        latency_ms = (time.monotonic() - start) * 1000
        return Result(ok=False, status=None, error=message, latency_ms=latency_ms)
