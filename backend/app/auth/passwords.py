"""Argon2id verification off the event loop, with equal work for unknown logins."""

from __future__ import annotations

import asyncio

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

_HASHER = PasswordHasher()
_DUMMY = _HASHER.hash("no-such-account")


def _verify(stored: str | None, password: str) -> bool:
    try:
        _HASHER.verify(stored or _DUMMY, password)
    except (Argon2Error, InvalidHashError):
        return False
    return stored is not None


async def verify(stored: str | None, password: str) -> bool:
    return await asyncio.to_thread(_verify, stored, password)
