from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


class State(str, Enum):
    UNKNOWN = "UNKNOWN"
    UP = "UP"
    DOWN = "DOWN"
    DOWN_ESCALATED = "DOWN_ESCALATED"


@dataclass
class Result:
    ok: bool
    status: int | None
    error: str | None
    latency_ms: float
    extracted: dict[str, str] = field(default_factory=dict)


@dataclass
class Outage:
    first_failure_at: datetime
    first_failure_monotonic: float
    last_reason: str
    escalated_at: datetime | None = None
    escalated_monotonic: float | None = None
    last_repeat_monotonic: float | None = None


@dataclass
class Stats:
    polls: int = 0
    successes: int = 0
    failures: int = 0
    outages: int = 0
    total_downtime: timedelta = field(default_factory=timedelta)
    longest_downtime: timedelta = field(default_factory=timedelta)
    started_at: datetime | None = None

    def record_outage(self, duration: timedelta) -> None:
        self.outages += 1
        self.total_downtime += duration
        if duration > self.longest_downtime:
            self.longest_downtime = duration

    def uptime_pct(self) -> float | None:
        if not self.started_at:
            return None
        elapsed = datetime.now(self.started_at.tzinfo) - self.started_at
        elapsed_s = elapsed.total_seconds()
        if elapsed_s <= 0:
            return None
        down_s = self.total_downtime.total_seconds()
        return max(0.0, min(100.0, 100.0 * (1.0 - down_s / elapsed_s)))
