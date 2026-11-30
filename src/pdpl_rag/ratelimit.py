"""A small per-visitor rate limiter for the public demo.

Every chat question costs model calls on the owner's API key, so each visitor
(by IP address) gets a limited number per minute and per day. Limits come from
environment variables; 0 switches a limit off.

  RATE_LIMIT_PER_MINUTE   default 5
  RATE_LIMIT_PER_DAY      default 50

The counts live in memory: they reset when the API restarts and are not shared
between several API processes. That is enough for a single-server demo; a
multi-server deployment would keep them in Redis instead.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, per_minute: int, per_day: int, clock=time.monotonic):
        self.windows = [(60.0, per_minute), (86_400.0, per_day)]
        self.clock = clock
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key: str) -> float:
        """Record a request from `key`. Returns 0 if allowed, otherwise the
        number of seconds until the visitor may try again."""
        now = self.clock()
        with self.lock:
            hits = self.hits[key]
            while hits and now - hits[0] >= self.windows[-1][0]:  # forget anything older than a day
                hits.popleft()
            for window, limit in self.windows:
                if limit <= 0:
                    continue
                recent = [t for t in hits if now - t < window]
                if len(recent) >= limit:
                    return recent[0] + window - now
            hits.append(now)
            return 0.0


def from_env() -> RateLimiter:
    return RateLimiter(
        per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE", "5")),
        per_day=int(os.getenv("RATE_LIMIT_PER_DAY", "50")),
    )
