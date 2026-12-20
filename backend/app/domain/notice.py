"""The versioned AI disclosure. Bump NOTICE_VERSION whenever this wording or its facts change."""

from __future__ import annotations

import hashlib
import json

from app.models import contracts as m

PROCESSORS = ["Gnani (speech)", "OpenAI (decisions)"]
FALLBACK_CONTACT = "the person who sent you this link"


def build(version: str, retention_days: int, contact: str) -> m.Notice:
    contact = contact or FALLBACK_CONTACT
    text = (
        "You will speak with an AI interviewer in a timed English voice interview. "
        "Your speech is processed by Gnani and the interview decisions by OpenAI. "
        "A person reviews the result and makes the hiring decision. "
        f"Audio is not stored. The transcript is kept for {retention_days} days and then deleted. "
        "You can decline, or withdraw at any time, which hides your interview at once and deletes it. "
        f"To ask for another interview format, contact {contact}.")
    return m.Notice(noticeVersion=version, text=text, processors=PROCESSORS, retentionDays=retention_days,
                    retainAudio=False, supportContact=contact)


def current(settings) -> m.Notice:
    return build(settings.notice_version, settings.retention_days, settings.support_contact)


def digest(notice: m.Notice) -> str:
    raw = json.dumps(notice.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()
