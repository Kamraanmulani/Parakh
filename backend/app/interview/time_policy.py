"""Server-owned time rules (backend.md "Time policy"). Pure functions: the caller supplies the clock."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.role_policy import profile_for

WRAP_LEAD_S = 15
SESSION_WARNING_S = 30


@dataclass(frozen=True)
class Budget:
    remaining_s: float
    must_close: bool  # inside the closing allowance
    reserve_reached: bool  # what is left belongs to later core questions
    can_advance: bool  # a next core exists and still fits
    can_probe: bool
    probe_cap_reached: bool
    has_gap: bool
    later_cores: int

    @property
    def time_blocked_probe(self) -> bool:
        """A probe was otherwise allowed: only the clock stops it."""
        return self.has_gap and not self.probe_cap_reached and not self.can_probe


def assess(*, budget_s: int, remaining_s: float, later_cores: int, probes_used: int, probe_limit: int,
           has_gap: bool, topic_left_s: float | None = None) -> Budget:
    profile = profile_for(budget_s)
    reserve = profile.closing_s + later_cores * profile.core_s
    must_close = remaining_s <= profile.closing_s
    reached = later_cores > 0 and remaining_s <= reserve
    capped = probes_used >= min(probe_limit, profile.max_probe_limit)
    share_left = topic_left_s is None or topic_left_s > 0
    return Budget(
        remaining_s=remaining_s, must_close=must_close, reserve_reached=reached,
        can_advance=later_cores > 0 and remaining_s >= profile.closing_s + profile.core_s,
        can_probe=(has_gap and not capped and share_left and not must_close and not reached
                   and remaining_s >= reserve + profile.probe_s),
        probe_cap_reached=capped, has_gap=has_gap, later_cores=later_cores)


def topic_share_s(budget_s: int, remaining_s: float, later_cores: int) -> float:
    """The time left, less the closing, split evenly across this and later core questions."""
    return max(0.0, (remaining_s - profile_for(budget_s).closing_s) / (later_cores + 1))


def clock_events(*, budget_s: int, deadline: datetime, topic: int, later_cores: int,
                 topic_started: datetime | None, topic_ends: datetime | None) -> list[tuple[datetime, str, str]]:
    """(when, name, once-only key), soonest first. The hard deadline belongs to the socket."""
    profile = profile_for(budget_s)
    close = deadline - timedelta(seconds=profile.closing_s)
    events = [(deadline - timedelta(seconds=SESSION_WARNING_S), "session_warning", "warn30"),
              (close, "close", "close")]
    if topic_ends and topic_started:
        wrap = topic_ends - timedelta(seconds=WRAP_LEAD_S)
        if wrap > topic_started:
            events.append((wrap, "topic_warning", f"wrap:{topic}"))
    if later_cores and topic_started:
        reserved = close - timedelta(seconds=later_cores * profile.core_s)
        if reserved > topic_started:  # a late start must not skip through every topic at once
            events.append((reserved, "reserve", f"reserve:{topic}"))
    return sorted(events)
