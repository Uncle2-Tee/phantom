"""In-memory sliding window limiter. Fine for one process; use Redis for multiple replicas."""
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import get_settings
from .netutil import client_ip

_hits: dict[tuple, deque] = defaultdict(deque)


def rate_limit(name: str, limit: int, window: int):
    async def dep(request: Request):
        if not get_settings().rate_limit_enabled:
            return
        key = (name, client_ip(request) or "unknown")
        q, now = _hits[key], time.monotonic()
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(429, "Too many requests", headers={"Retry-After": str(window)})
        q.append(now)
    return dep
