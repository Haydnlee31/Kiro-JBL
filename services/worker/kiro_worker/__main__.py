"""Kiro worker: reminder scheduler + outbox dispatcher + companion nudges + retention.

Run: uv run python -m kiro_worker
Real-time call assist and Companion voice run over FastAPI WebSockets (`kiro_api.rtc`).
Multiple worker instances are safe: outbox/reminder rows are claimed with FOR UPDATE SKIP LOCKED.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import socket
from datetime import UTC, datetime

from sqlalchemy import select

from kiro_api.config import get_settings
from kiro_api.core import set_state
from kiro_api.db import reset_engine, session_scope, validate_database
from kiro_api.domain.delivery import dispatch_pending
from kiro_api.domain.reminders import tick
from kiro_api.domain.scheduling import reconcile
from kiro_api.models import ActionProposal
from kiro_api.privacy import configure_logging

configure_logging(get_settings().app_env == "development")
log = logging.getLogger("kiro.worker")
INSTANCE = f"{socket.gethostname()}-{datetime.now(UTC).strftime('%H%M%S')}"


async def retention_loop() -> None:
    from kiro_api.retention import purge

    while True:
        try:
            n = await purge()
            if n:
                unit = "practice workspaces" if get_settings().app_env == "practice" else "segments and turns"
                log.info("retention purged %d %s", n, unit)
        except Exception:
            log.exception("retention error")
        await asyncio.sleep(3600)


async def companion_loop() -> None:
    """In-app nudges (never calls), trend alerts, idle-session cleanup."""
    from kiro_api.domain.companion import companion_tick

    while True:
        try:
            r = await companion_tick()
            if any(r.values()):
                log.info("companion tick nudges=%d trend_alerts=%d expired=%d", r["nudges"], r["trend_alerts"], r["expired"])
        except Exception:
            log.exception("companion tick error")
        await asyncio.sleep(30)


async def scheduler_loop() -> None:
    while True:
        try:
            await tick()
            await dispatch_pending()
            async with session_scope() as db:
                unknown = list((await db.execute(select(ActionProposal.id).where(ActionProposal.status == "unknown"))).scalars())
            for aid in unknown:
                await reconcile(aid)
            async with session_scope() as db:
                await set_state(db, "worker_heartbeat", {
                    "at": datetime.now(UTC).isoformat(),
                    "instance": INSTANCE,
                    "environment": get_settings().app_env,
                    "ai_mode": get_settings().ai_mode,
                    "default_provider": get_settings().ai_provider,
                    "scheduling": get_settings().effective_scheduling,
                    "orchestrator": get_settings().ai_model("orchestrator"),
                })
        except Exception:
            log.exception("scheduler loop error")
        await asyncio.sleep(2)


async def main() -> None:
    s = get_settings()
    s.validate_runtime()
    async with session_scope() as db:
        await validate_database(db)
    log.info(
        "kiro worker starting instance=%s ai_mode=%s orchestrator=%s",
        INSTANCE,
        s.ai_mode,
        s.model_label("orchestrator"),
    )
    tasks = [
        asyncio.create_task(scheduler_loop()),
        asyncio.create_task(retention_loop()),
        asyncio.create_task(companion_loop()),
    ]
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    log.info("shutting down")
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await reset_engine()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-media", action="store_true", help="Kept for CLI compatibility (media runs in API WS)")
    ap.parse_args()
    asyncio.run(main())
