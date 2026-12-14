import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from types import SimpleNamespace as NS

from app import netutil
from app.config import Settings


def test_hosted_postgres_urls_get_the_async_driver():
    for raw in ("postgres://u:p@h:5432/db", "postgresql://u:p@h:5432/db"):
        assert Settings(database_url=raw).database_url == "postgresql+asyncpg://u:p@h:5432/db"
    assert Settings(database_url="sqlite+aiosqlite:///x.db").database_url == "sqlite+aiosqlite:///x.db"
    assert Settings(database_url="postgresql+asyncpg://u@h/db").database_url == "postgresql+asyncpg://u@h/db"


def test_cookie_path_is_configurable_for_the_dashboard_proxy():
    assert Settings().cookie_path == "/auth" and Settings(cookie_path="/api/auth").cookie_path == "/api/auth"


def test_client_ip_trusts_forwarded_for_only_when_told_to(monkeypatch):
    req = NS(headers={"x-forwarded-for": "203.0.113.9, 10.0.0.2"}, client=NS(host="10.0.0.2"))
    monkeypatch.setattr(netutil, "get_settings", lambda: NS(trust_proxy=False))
    assert netutil.client_ip(req) == "10.0.0.2"            # a client can't fake its address by sending the header
    monkeypatch.setattr(netutil, "get_settings", lambda: NS(trust_proxy=True))
    assert netutil.client_ip(req) == "203.0.113.9"
    assert netutil.client_ip(None) is None
