"""Process logging and HTTP boundaries for the API and worker."""

from __future__ import annotations

import logging
import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY = 256 * 1024
PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
OVERSIZED = {"code": "payload_too_large", "message": "The request is too large."}


class PrivateHTTP:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = Headers(scope=scope).get("content-length")
        if length is not None and (len(length) > 12 or not length.isascii() or not length.isdigit() or int(length) > MAX_BODY):
            await JSONResponse({"error": OVERSIZED}, status_code=413, headers=PRIVATE_HEADERS)(scope, receive, send)
            return
        remaining = MAX_BODY

        async def bounded_receive() -> Message:
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(status_code=413, detail=OVERSIZED)
            return message

        async def private_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in PRIVATE_HEADERS.items():
                    if name == "Cache-Control" and headers.get(name) == "no-store":
                        continue
                    headers[name] = value
            await send(message)

        await self.app(scope, bounded_receive, private_send)


class PrivateLogs(logging.Filter):
    ticket = re.compile(r"""([?&](?:ticket|token|access_token|key)=)[^&#\s"']+""", re.IGNORECASE)

    def __init__(self, development: bool) -> None:
        super().__init__()
        self.development = development

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            record.args = tuple(
                self.ticket.sub(r"\1[redacted]", arg) if isinstance(arg, str) else arg for arg in record.args
            )
        message = record.getMessage()
        redacted = self.ticket.sub(r"\1[redacted]", message)
        if not self.development and record.exc_info:
            kind = record.exc_info[0]
            redacted += f" [{kind.__name__ if kind else 'Exception'}]"
            record.exc_info = record.exc_text = record.stack_info = None
        if redacted != message:
            record.msg, record.args = redacted, ()
        return True


def configure_logging(development: bool) -> PrivateLogs:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    guard = PrivateLogs(development)
    for name in (None, "uvicorn", "uvicorn.error", "uvicorn.access", "websockets.server"):
        logger = logging.getLogger(name)
        for handler in logger.handlers:
            handler.addFilter(guard)
        if name:
            logger.addFilter(guard)
    for name in ("httpx", "httpcore", "openai", "google_genai", "websockets"):
        logging.getLogger(name).setLevel(logging.WARNING)
    return guard
