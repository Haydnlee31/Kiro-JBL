from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import family_events
from . import schemas as S
from .config import get_settings
from .db import session_scope
from .routers import (
    assist,
    auth,
    calls,
    companion,
    conversations,
    family,
    family_voice,
    misc,
    scheduling,
    staff,
)
from .rtc import router as rtc_router
from .ws import hub
from .ws import router as ws_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("kiro.api")


class EventTicketFilter(logging.Filter):
    # Uvicorn writes WebSocket handshake URLs to its error logger even with access logs off.
    ticket = re.compile(r"""([?&]ticket=)[^&#\s"']+""")

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if self.ticket.search(message):
            record.msg = self.ticket.sub(r"\1[redacted]", message)
            record.args = ()
        return True


event_ticket_filter = EventTicketFilter()
for server_logger in ("uvicorn.error", "uvicorn.access", "websockets.server"):
    logging.getLogger(server_logger).addFilter(event_ticket_filter)


async def _maintenance() -> None:
    """Call ring timeouts / abandoned-call cleanup (idempotent CAS; safe alongside the worker)."""
    from .domain.calls import expire_abandoned, expire_ringing

    while True:
        try:
            async with session_scope() as db:
                await expire_ringing(db)
            async with session_scope() as db:
                await expire_abandoned(db)
        except Exception:
            log.exception("maintenance error")
        await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .ai.adapters import warm_connection

    await hub.start()
    await family_events.hub.start()
    task = asyncio.create_task(_maintenance())
    asyncio.create_task(warm_connection())
    yield
    task.cancel()
    await family_events.hub.stop()
    await hub.stop()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Kiro API", version="0.1.0", lifespan=lifespan,
                  description="Human-to-human multilingual nurse calling with reviewed AI assistance. Synthetic data only.")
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
                            status_code=500)

    for r in (auth.router, conversations.router, calls.router, staff.router, scheduling.router, misc.router,
              companion.router, family.router, family_voice.router, family_events.router, assist.router, ws_router,
              rtc_router):
        app.include_router(r)

    @app.get("/v1/_schemas/events", response_model=S.EventSchemas, tags=["contracts"], include_in_schema=True)
    async def event_schemas():  # pragma: no cover - contract export only
        raise StarletteHTTPException(404)

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True}

    return app


app = create_app()
