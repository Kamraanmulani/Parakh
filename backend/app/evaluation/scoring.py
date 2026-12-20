"""Coverage and weighted score, in code only (decimal arithmetic)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def score(ratings: list[dict]) -> tuple[int, float | None]:
    """(coverageBp, overall). `overall` exists only when every weight is supported."""
    supported = [r for r in ratings if r["status"] == "supported"]
    coverage = sum(r["weightBp"] for r in supported)
    if coverage != 10000:
        return coverage, None
    points = sum(Decimal(r["weightBp"]) * r["level"] for r in supported)
    return coverage, float((points * 100 / 30000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
