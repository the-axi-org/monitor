from __future__ import annotations

import re
from datetime import datetime, timedelta

_DURATION_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$", re.IGNORECASE)
_UNIT_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(value: str) -> float:
    match = _DURATION_PATTERN.match(value)
    if not match:
        raise ValueError(
            f"Invalid duration {value!r}. Use forms like '30s', '5m', '1h', '2d', or bare seconds."
        )
    number, unit = match.groups()
    return float(number) * _UNIT_SECONDS[unit.lower()]


def format_timestamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S %Z").strip()


def format_duration(td: timedelta) -> str:
    total = max(0, int(td.total_seconds()))
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours >= 1:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}m {seconds}s"
