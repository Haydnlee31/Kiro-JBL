"""Tiny in-process background task registry (keeps references; lets tests drain work deterministically)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine

log = logging.getLogger("kiro.tasks")
_pending: set[asyncio.Task] = set()


def spawn(coro: Coroutine) -> asyncio.Task:
    t = asyncio.create_task(coro)
    _pending.add(t)

    def _done(task: asyncio.Task) -> None:
        _pending.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("background task failed: %s", type(task.exception()).__name__, exc_info=task.exception())

    t.add_done_callback(_done)
    return t


async def drain(timeout: float = 30) -> None:
    while _pending:
        await asyncio.wait_for(asyncio.gather(*list(_pending), return_exceptions=True), timeout)
        # Finished jobs may still have their bookkeeping callbacks on the event loop.
        await asyncio.sleep(0)
