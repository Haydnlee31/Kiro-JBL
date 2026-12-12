from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import asyncpg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import family_events
from . import schemas as S
from .config import get_settings
from .core import get_state
from .db import reset_engine, session_scope, validate_database
from .privacy import PRIVATE_HEADERS, PrivateHTTP, configure_logging
from .routers import (
    assist,
    auth,
    calls,
    companion,
    conversations,
    family,
    misc,
    scheduling,
    staff,
)
from .rtc import router as rtc_router
from .rtc import rtc_hub
from .ws import hub
from .ws import router as ws_router

event_ticket_filter = configure_logging(get_settings().app_env == "development")
log = logging.getLogger("kiro.api")


async def _maintenance() -> None:
    """Call ring timeouts / abandoned-call cleanup (idempotent CAS; safe alongside the worker)."""
    from .domain.calls import expire_abandoned, expire_ringing

    while True:
        try:
            async with session_scope() as db:
                await expire_ringing(db)
            async with session_scope() as db:
                await expire_abandoned(db)
            await rtc_hub.retire_finished_calls()
            await rtc_hub.close_revoked_sessions()
        except Exception:
            log.exception("maintenance error")
        await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .ai.adapters import warm_connection

    async with session_scope() as db:
        await validate_database(db)
    background = []
    try:
        await hub.start()
        await family_events.hub.start()
        background.append(asyncio.create_task(_maintenance()))
        if get_settings().call_media_provider == "livekit":
            from .livekit_media import monitor

            background.append(asyncio.create_task(monitor()))
        background.append(asyncio.create_task(warm_connection()))
        yield
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await asyncio.gather(family_events.hub.stop(), hub.stop(), return_exceptions=True)
        from .ai.openai_provider import close_clients

        await close_clients()
        await reset_engine()


def create_app() -> FastAPI:
    s = get_settings()
    s.validate_runtime()
    app = FastAPI(title="Kiro API", version="0.1.0", lifespan=lifespan,
                  openapi_url="/openapi.json" if s.app_env == "development" else None,
                  description="Multilingual clinic messaging and human calls with reviewed AI assistance.")
    app.add_middleware(PrivateHTTP)
    app.add_middleware(
        CORSMiddleware, allow_origins=s.allowed_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["content-type", "x-kiro-csrf"],
        expose_headers=["x-kiro-text-hash", "x-kiro-synthetic-voice"],
    )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
        return JSONResponse({"error": detail}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        fields = [".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()]
        return JSONResponse({"error": {"code": "invalid_input", "message": "Some fields are invalid.", "fields": fields}},
                            status_code=422)

    @app.exception_handler(IntegrityError)
    async def integrity_error(_: Request, exc: IntegrityError):
        log.info("integrity conflict: %s", type(exc.orig).__name__)
        return JSONResponse({"error": {"code": "conflict", "message": "This change conflicts with another update."}},
                            status_code=409)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse({"error": {"code": "internal", "message": "Something went wrong. Please try again."}},
                            status_code=500, headers=PRIVATE_HEADERS)

    for r in (auth.router, conversations.router, calls.router, staff.router, scheduling.router, misc.router,
              companion.router, family.router, family_events.router, assist.router, ws_router,
              rtc_router):
        app.include_router(r)

    @app.get("/v1/_schemas/events", response_model=S.EventSchemas, tags=["contracts"], include_in_schema=True)
    async def event_schemas():  # pragma: no cover - contract export only
        raise StarletteHTTPException(404)

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True}

    @app.get("/readyz", include_in_schema=False)
    async def readyz():
        if not hub.listener.healthy or not family_events.hub.listener.healthy:
            return JSONResponse({"ok": False}, status_code=503)
        try:
            async with asyncio.timeout(3), session_scope() as db:
                heartbeat = await get_state(db, "worker_heartbeat")
                age = (datetime.now(UTC) - datetime.fromisoformat(heartbeat["at"])).total_seconds()
                if (-5 <= age <= 30 and heartbeat.get("environment") == s.app_env
                        and heartbeat.get("scheduling") == s.effective_scheduling
                        and heartbeat.get("ai_mode") == s.ai_mode and heartbeat.get("default_provider") == s.ai_provider):
                    return {"ok": True}
        except (KeyError, ValueError, TypeError):
            pass
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, SQLAlchemyError) as exc:
            log.warning("Readiness check failed: %s", type(exc).__name__)
        return JSONResponse({"ok": False}, status_code=503)

    return app


app = create_app()
