from fastapi import Request

from .models import AuditLog
from .netutil import client_ip


async def audit(session, action: str, user_id: str | None = None,
                request: Request | None = None, detail: dict | None = None):
    """Adds an audit row (caller commits). NEVER put secrets in `detail`."""
    session.add(AuditLog(
        user_id=user_id, action=action, detail=detail,
        ip=client_ip(request),
        ua=(request.headers.get("user-agent", "")[:200] if request else None),
    ))
