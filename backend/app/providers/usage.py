"""What one piece of work cost at the provider, and why a call failed. No content, only counts.

A caller sets `METER` to a fresh dict; model calls made underneath add to it.
"""

from __future__ import annotations

from contextvars import ContextVar

METER: ContextVar[dict | None] = ContextVar("provider_meter", default=None)


def add(**counts: object) -> None:
    """Add whole numbers to the current meter. Anything the provider did not report is left out."""
    meter = METER.get()
    if meter is None:
        return
    for key, value in counts.items():
        if type(value) is int and value >= 0:
            meter[key] = meter.get(key, 0) + value


def failure_code(exc: BaseException) -> str:
    """`throttled`, `timeout` or `error`. Never the provider's own words."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if status == 429:
        return "throttled"
    return "timeout" if isinstance(exc, TimeoutError) else "error"
