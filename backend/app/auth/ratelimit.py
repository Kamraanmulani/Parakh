"""Bounded in-process sliding window. One API process for this build; move to MongoDB to scale out."""

from __future__ import annotations

import time
from collections import deque

from app.errors import ApiError

MAX_KEYS = 10_000


class RateLimiter:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.hits: dict[str, tuple[float, deque[float]]] = {}  # key -> (window, hit times)

    def hit(self, key: str, limit: int, window_s: float) -> None:
        now = self.clock()
        if key not in self.hits and len(self.hits) >= MAX_KEYS:
            self.hits = {k: v for k, v in self.hits.items() if v[1][-1] > now - v[0]}
            while len(self.hits) >= MAX_KEYS:
                del self.hits[next(iter(self.hits))]
        times = self.hits.get(key, (window_s, deque()))[1]
        while times and times[0] <= now - window_s:
            times.popleft()
        if len(times) >= limit:
            raise ApiError(429, "RATE_LIMITED", "Too many attempts. Try again shortly.", retryable=True,
                           retry_after=max(1, int(times[0] + window_s - now) + 1))
        times.append(now)
        self.hits[key] = (window_s, times)

    def reset(self, key: str) -> None:
        self.hits.pop(key, None)
