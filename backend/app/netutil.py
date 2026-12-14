"""Client IP, correct both directly and behind a proxy (the dashboard's /api rewrite plus the host's load balancer)."""
from fastapi import Request

from .config import get_settings


def client_ip(request: Request | None) -> str | None:
    if request is None:
        return None
    if get_settings().trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        first = fwd.split(",")[0].strip()
        if first:
            return first[:45]
    return request.client.host if request.client else None
