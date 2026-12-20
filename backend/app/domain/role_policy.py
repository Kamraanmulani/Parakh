"""Publication rules the wire model cannot express: locale, probe caps, text and time reserves.

The wire model already enforces 10,000 basis points, four anchors, one core question per
criterion and probe limits of 0-2.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.errors import ApiError
from app.models.contracts import RoleInput

LOCALES = ("en-IN", "en")  # "en" is what the seeded presets carry
GAP_CODE = re.compile(r"[A-Z][A-Z0-9_]{2,63}")


@dataclass(frozen=True)
class TimeProfile:
    opening_s: int
    closing_s: int
    core_s: int
    probe_s: int
    max_probe_limit: int


FULL = TimeProfile(20, 20, 90, 45, 2)
DEMO = TimeProfile(10, 10, 45, 25, 1)
DEMO_BELOW_S = 300


def profile_for(budget_s: int) -> TimeProfile:
    return DEMO if budget_s < DEMO_BELOW_S else FULL


def check(role: RoleInput) -> None:
    fields: list[dict[str, str]] = []

    def bad(path: str, message: str) -> None:
        fields.append({"path": "body." + path, "message": message})

    def text(path: str, value: str) -> None:
        if not value.strip():
            bad(path, "Must not be blank.")

    for name in ("title", "level", "description"):
        text(name, getattr(role, name))
    if role.locale not in LOCALES:
        bad("locale", "Only English (en-IN) is supported.")
    profile = profile_for(role.budgetS)
    for i, criterion in enumerate(role.criteria):
        at = f"criteria.{i}"
        text(f"{at}.name", criterion.name)
        text(f"{at}.coreQuestion", criterion.coreQuestion)
        for j, anchor in enumerate(criterion.anchors):
            text(f"{at}.anchors.{j}", anchor)
        if criterion.probeLimit > profile.max_probe_limit:
            bad(f"{at}.probeLimit", "A short interview allows one probe per criterion.")
        codes = set()
        for j, probe in enumerate(criterion.probes):
            text(f"{at}.probes.{j}.text", probe.text)
            if not GAP_CODE.fullmatch(probe.gapCode):
                bad(f"{at}.probes.{j}.gapCode", "Use an upper-case code such as STALE_READ_WINDOW.")
            elif probe.gapCode in codes:
                bad(f"{at}.probes.{j}.gapCode", "Gap codes must be unique within a criterion.")
            codes.add(probe.gapCode)
    needed = profile.opening_s + profile.closing_s + profile.core_s * len(role.criteria)
    if role.budgetS < needed:
        bad("budgetS", f"These criteria need at least {needed} seconds.")
    if fields:
        raise ApiError(422, "VALIDATION_ERROR", "Invalid request.", fields=fields)
