import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import get_settings
from .db import SessionLocal, init_db
from . import notify
from .orchestrator import monitor_once

log = logging.getLogger("app")
settings = get_settings()


async def _monitor_loop():
    while True:
        try:
            async with SessionLocal() as session:
                await monitor_once(session)
        except Exception:  # noqa: BLE001
            log.exception("monitor loop error")
        await asyncio.sleep(settings.monitor_interval_seconds)


async def _delivery_loop():
    while True:
        await asyncio.sleep(settings.notify_interval_seconds)
        try:
            async with SessionLocal() as session:
                await notify.deliver_due(session)
                await notify.prune(session)
        except Exception:  # noqa: BLE001
            log.exception("notification delivery loop error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.env != "dev":
        assert len(settings.jwt_secret) >= 32 and settings.jwt_secret != "change-me", "weak JWT_SECRET"
        assert settings.cookie_secure, "COOKIE_SECURE must be true in production"
        assert settings.mail_backend in ("smtp", "resend") and settings.mail_from, "configure a real MAIL_BACKEND and MAIL_FROM"
    await init_db()
    internal = settings.app_role in ("internal", "all")
    tasks = [asyncio.create_task(_monitor_loop()), asyncio.create_task(_delivery_loop())] if internal else []
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="Trading Platform API", lifespan=lifespan,
              docs_url="/docs" if settings.env == "dev" else None, redoc_url=None,
              openapi_url="/openapi.json" if settings.env == "dev" else None)

if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
    return resp


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    # FastAPI's default 422 body echoes the submitted `input` back, which would leak
    # broker passwords. Return only location + message.
    errs = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errs})


if settings.app_role in ("public", "all"):
    from .api import accounts, auth, billing, bot, history, notifications, strategies
    app.include_router(auth.router)
    app.include_router(accounts.router)
    app.include_router(history.router)
    app.include_router(bot.router)
    app.include_router(billing.router)
    app.include_router(notifications.router)
    app.include_router(strategies.router)

if settings.app_role in ("internal", "all"):
    from .api import internal
    app.include_router(internal.router)


@app.get("/healthz")
async def healthz():
    return {"ok": True, "role": settings.app_role}
