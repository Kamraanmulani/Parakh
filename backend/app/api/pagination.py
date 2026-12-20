"""Newest-first keyset pagination on (createdAt, _id) with an opaque cursor."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

from app.errors import ApiError

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MS = timedelta(milliseconds=1)


def _encode(doc: dict) -> str:
    raw = json.dumps([(doc["createdAt"] - EPOCH) // MS, doc["_id"]])
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _after(cursor: str) -> dict:
    try:
        if len(cursor) > 256:
            raise ValueError
        ms, record_id = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        if type(ms) is not int or not isinstance(record_id, str):
            raise ValueError
        at = EPOCH + ms * MS
    except (ValueError, TypeError, OverflowError):
        raise ApiError(422, "VALIDATION_ERROR", "Invalid request.",
                       fields=[{"path": "query.cursor", "message": "Invalid value."}]) from None
    return {"$or": [{"createdAt": {"$lt": at}}, {"createdAt": at, "_id": {"$lt": record_id}}]}


async def page(collection, query: dict, cursor: str | None, limit: int) -> tuple[list[dict], str | None]:
    if cursor is not None:
        query = {"$and": [query, _after(cursor)]}
    docs = await collection.find(query).sort([("createdAt", -1), ("_id", -1)]).limit(limit + 1).to_list()
    return docs[:limit], _encode(docs[limit - 1]) if len(docs) > limit else None
