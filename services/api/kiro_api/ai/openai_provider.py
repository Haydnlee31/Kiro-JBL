"""Server-only OpenAI connections. No implicit retries, persistence, or cross-provider fallback."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

from openai import AsyncOpenAI

from ..config import Settings
from . import AIUnavailable

log = logging.getLogger("kiro.openai")
_clients: dict[tuple[str, float], AsyncOpenAI] = {}


def client(settings: Settings) -> AsyncOpenAI:
    if settings.ai_provider != "openai" or not settings.live_ai_configured:
        raise AIUnavailable("OpenAI is not configured")
    key = (settings.openai_api_key, settings.ai_timeout_s)
    if key not in _clients:
        _clients[key] = AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url="https://api.openai.com/v1",
            timeout=settings.ai_timeout_s,
            max_retries=0,
        )
    return _clients[key]


async def close_clients() -> None:
    clients = list(_clients.values())
    _clients.clear()
    await asyncio.gather(*(connection.close() for connection in clients))


async def structured_text(
    settings: Settings,
    model: str,
    system: str,
    user: dict,
    schema: dict,
    name: str,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
) -> str:
    request = {
        "model": model,
        "instructions": system,
        "input": json.dumps(user, ensure_ascii=False, default=str),
        "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
        "store": False,
    }
    try:
        async with asyncio.timeout(settings.ai_timeout_s):
            responses = client(settings).responses
            if on_delta is not None:
                async with responses.stream(**request) as stream:
                    async for event in stream:
                        if event.type == "response.output_text.delta":
                            await on_delta(event.delta)
                        elif event.type in ("response.refusal.delta", "response.failed", "response.incomplete", "error"):
                            raise AIUnavailable("Incomplete provider response")
                    response = await stream.get_final_response()
            else:
                response = await responses.create(**request)
            if response.status != "completed" or not response.output_text:
                raise AIUnavailable("No completed provider response")
            return response.output_text
    except AIUnavailable:
        raise
    except Exception as exc:
        log.warning("OpenAI request failed (%s): %s", name, type(exc).__name__)
        raise AIUnavailable("OpenAI request failed") from exc
