"""A payload-free account wakeup. Requests following the wakeup always recheck current grants."""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from contextlib import suppress
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .auth import enabled_account, verify_ws_ticket
from .config import get_settings
from .db import sessionmaker
from .domain.family import FAMILY_CHANNEL
from .models import AuthSession, User
from .notifications import NotificationListener

router = APIRouter()


class FamilyHub:
    def __init__(self):
        self.listeners: dict[uuid.UUID, set[asyncio.Event]] = defaultdict(set)
        self.listener = NotificationListener(FAMILY_CHANNEL, self.wake, self.wake_all)

    async def start(self):
        await self.listener.start()

    def wake_all(self):
        for signals in self.listeners.values():
            for signal in signals:
                signal.set()

    def wake(self, _conn, _pid, _channel, raw):
        try:
            user_id = uuid.UUID(raw)
        except ValueError:
            return
        for signal in self.listeners.get(user_id, ()):
            signal.set()

    async def stop(self):
        await self.listener.stop()


hub = FamilyHub()


async def valid_session(user_id, session_id) -> bool:
    async with sessionmaker()() as db:
        sess = await db.get(AuthSession, session_id)
        user = await db.get(User, user_id)
        return bool(
            sess
            and sess.expires_at > datetime.now(UTC)
            and sess.user_id == user_id
            and user
            and enabled_account(user)
            and user.role in ("caregiver", "patient")
        )


@router.websocket("/v1/family/events")
async def events(ws: WebSocket, ticket: str = ""):
    origin = ws.headers.get("origin")
    if origin and origin not in get_settings().allowed_origins:
        await ws.close(code=4003)
        return
    ids = verify_ws_ticket(ticket)
    if not ids or not await valid_session(*ids):
        await ws.close(code=4001)
        return
    await ws.accept()
    user_id, session_id = ids
    signal = asyncio.Event()
    listeners = hub.listeners[user_id]
    listeners.add(signal)
    signal.set()  # reconnect/resync always forces a fresh, scoped snapshot

    async def send_invalidations():
        while True:
            try:
                await asyncio.wait_for(signal.wait(), timeout=20)
                frame = "invalidate"
            except TimeoutError:
                # Time-based expiry and missed notifications still get a fresh scoped read.
                # A routine check can preserve open disclosures and focus while it resolves.
                frame = "refresh"
            signal.clear()
            if not await valid_session(user_id, session_id):
                await ws.close(code=4001)
                return
            await ws.send_json({"type": frame})

    async def watch_disconnect():
        while True:
            if (await ws.receive())["type"] == "websocket.disconnect":
                return
            # There are no subscriptions or cursors in this account-scoped feed.

    tasks = [asyncio.create_task(send_invalidations()), asyncio.create_task(watch_disconnect())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            with suppress(WebSocketDisconnect):
                task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        listeners.discard(signal)
        if not listeners:
            hub.listeners.pop(user_id, None)
