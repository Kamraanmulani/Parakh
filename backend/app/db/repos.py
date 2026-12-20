"""Expiry-aware and ownership-scoped reads; expiry uses MongoDB server time, not TTL lag."""

from app.errors import ApiError


def active_filter(query: dict, *, expiry: str = "expiresAt") -> dict:
    return {"$and": [query, {"revokedAt": None}, {"suppressed": {"$ne": True}},
                     {"$expr": {"$gt": ["$" + expiry, "$$NOW"]}}]}


async def find_active(db, collection: str, query: dict, *, session=None):
    if collection not in {"sessions", "invitations", "request_keys"}:
        raise ValueError("unsupported expiring collection")
    return await db[collection].find_one(active_filter(query), session=session)


async def find_owned(db, collection: str, record_id: str, workspace_id: str) -> dict:
    """A record of this workspace, or 404: foreign and missing IDs are indistinguishable."""
    if collection not in {"roles", "attempts", "invitations"}:
        raise ValueError("unsupported owned collection")
    doc = await db[collection].find_one({"_id": record_id, "workspaceId": workspace_id})
    if doc is None:
        raise ApiError(404, "NOT_FOUND", "Not found.")
    return doc
