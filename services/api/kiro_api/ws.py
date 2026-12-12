"""Authenticated WebSocket event stream with cursor-based replay.

Protocol (JSON):
  client -> {"type":"subscribe","cursors":{"<conversation_id>": <last_seen_sequence>}}
  client -> {"type":"ping"}                      (every ~20s; also records presence)
  server -> {"type":"event", "event": EventEnvelope}
  server -> {"type":"resync","conversation_id": "..."}   (history gap too large: fetch a snapshot)
  server -> {"type":"pong"} | {"type":"ready","conversations":[...]}

Visibility is decided per event and per subscriber on the server. Staff-audience events are never sent to
patients, so patient sequences may have gaps; clients deduplicate by event_id. Delivery is at-least-once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from .auth import accessible_conversation_ids, enabled_account, verify_ws_ticket
from .config import get_settings
from .core import EVENT_CHANNEL, event_envelope
from .db import sessionmaker
from .models import AuthSession, Event, User
from .notifications import NotificationListener

log = logging.getLogger("kiro.ws")
router = APIRouter()
REPLAY_LIMIT = 500


class Conn:
    def __init__(self, ws: WebSocket, user: User, session_id: uuid.UUID, conv_ids: set[uuid.UUID]):
        self.ws = ws
        self.user_id = user.id
        self.role = user.role
        self.is_staff = user.role in ("nurse", "doctor")
        self.session_id = session_id
        self.conv_ids = conv_ids
        self.subscribed: set[uuid.UUID] = set()
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=2000)

    def can_see(self, ev: Event) -> bool:
        return ev.conversation_id in self.subscribed and (ev.audience == "all" or self.is_staff)


class Hub:
    def __init__(self) -> None:
        self.conns: set[Conn] = set()
        self.listener = NotificationListener(EVENT_CHANNEL, self._notify, self._resync)
        self._task: asyncio.Task | None = None
        self._notify_q: asyncio.Queue[str | None] = asyncio.Queue(maxsize=4096)

    async def start(self) -> None:
        if self._task is not None:
            return
        self._notify_q = asyncio.Queue(maxsize=4096)
        await self.listener.start()
        self._task = asyncio.create_task(self._pump())

    def _notify(self, _connection, _pid, _channel, payload: str) -> None:
        if self._notify_q.full():
            self._resync()
        else:
            self._notify_q.put_nowait(payload)

    def _resync(self) -> None:
        while not self._notify_q.empty():
            self._notify_q.get_nowait()
        self._notify_q.put_nowait(None)

    async def stop(self) -> None:
        await self.listener.stop()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _replay_clients(self) -> None:
        await asyncio.gather(*(connection.ws.close(code=4008) for connection in tuple(self.conns)),
                             return_exceptions=True)

    async def _pump(self) -> None:
        while True:
            msg = await self._notify_q.get()
            if msg is None:
                await self._replay_clients()
                continue
            try:
                conv_s, seq_s = msg.split(":")
                conv_id = uuid.UUID(conv_s)
                sequence = int(seq_s)
            except ValueError:
                continue
            try:
                if not any(conv_id in c.subscribed for c in self.conns):
                    continue
                async with sessionmaker()() as db:
                    ev = (await db.execute(select(Event).where(Event.conversation_id == conv_id,
                                                               Event.sequence == sequence))).scalar_one_or_none()
                if ev is None:
                    continue
                env = {"type": "event", "event": event_envelope(ev)}
                for c in list(self.conns):
                    if c.can_see(ev):
                        try:
                            c.queue.put_nowait(env)
                        except asyncio.QueueFull:
                            await c.ws.close(code=4008)  # slow consumer: client reconnects and replays
            except Exception:
                log.exception("Event delivery interrupted; refreshing subscriptions")
                self._resync()


hub = Hub()


async def _sender(conn: Conn) -> None:
    while True:
        batch = [await conn.queue.get()]
        while len(batch) < 64 and not conn.queue.empty():
            batch.append(conn.queue.get_nowait())
        heartbeat = any(msg["type"] == "pong" for msg in batch)
        async with sessionmaker()() as db:
            query = select(User).join(AuthSession, AuthSession.user_id == User.id).where(
                User.id == conn.user_id, AuthSession.id == conn.session_id, AuthSession.expires_at > datetime.now(UTC))
            # Serialize a presence update with a simultaneous logout from this browser.
            if heartbeat:
                await db.get(User, conn.user_id, with_for_update=True)
            user = await db.scalar(query.with_for_update(of=AuthSession) if heartbeat else query)
            if not user or user.role != conn.role or not enabled_account(user):
                await conn.ws.close(code=4001)
                return
            if heartbeat:
                user.last_seen_at = datetime.now(UTC)
                await db.commit()
            # Queued replay can outlive an assignment or a browser sign-in. Recheck the
            # current patient scope before releasing a batch from that original socket.
            needs_scope = any(msg["type"] in ("event", "resync") for msg in batch)
            allowed = {str(cid) for cid in await accessible_conversation_ids(db, user)} if needs_scope else set()
        for msg in batch:
            cid = msg.get("event", {}).get("conversation_id") or msg.get("conversation_id")
            if cid is None or cid in allowed:
                await conn.ws.send_text(json.dumps(msg, ensure_ascii=False))


@router.websocket("/v1/events")
async def events(ws: WebSocket, ticket: str = "") -> None:
    s = get_settings()
    origin = ws.headers.get("origin")
    if origin and origin not in s.allowed_origins:
        await ws.close(code=4003)
        return
    ids = verify_ws_ticket(ticket)
    if ids is None:
        await ws.close(code=4001)
        return
    user_id, session_id = ids
    async with sessionmaker()() as db:
        user = await db.get(User, user_id, with_for_update=True)
        sess = await db.get(AuthSession, session_id, with_for_update=True)
        if not sess or not user or not enabled_account(user) or sess.user_id != user.id or sess.expires_at < datetime.now(UTC):
            await ws.close(code=4001)
            return
        conv_ids = set(await accessible_conversation_ids(db, user))
        user.last_seen_at = datetime.now(UTC)
        await db.commit()
    await ws.accept()
    conn = Conn(ws, user, session_id, conv_ids)

    async def receive() -> None:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "ping":
                await conn.queue.put({"type": "pong"})
            elif msg.get("type") == "subscribe" and isinstance(msg.get("cursors"), dict):
                await _subscribe(conn, msg["cursors"])
    await ws.send_text(json.dumps({"type": "ready", "conversations": [str(c) for c in conv_ids]}))
    hub.conns.add(conn)
    tasks = [asyncio.create_task(_sender(conn)), asyncio.create_task(receive())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    finally:
        hub.conns.discard(conn)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _subscribe(conn: Conn, cursors: dict) -> None:
    for conv_s, cursor in cursors.items():
        try:
            conv_id = uuid.UUID(conv_s)
            cursor = int(cursor)
        except (ValueError, TypeError):
            continue
        if conv_id not in conn.conv_ids:
            continue  # silently ignore unauthorized subscriptions (no existence leak)
        conn.subscribed.add(conv_id)
        if not 0 <= cursor <= 2**31 - 1:
            await conn.queue.put({"type": "resync", "conversation_id": conv_s})
            continue
        async with sessionmaker()() as db:
            q = select(Event).where(Event.conversation_id == conv_id, Event.sequence > cursor)
            if not conn.is_staff:
                q = q.where(Event.audience == "all")
            rows = (await db.execute(q.order_by(Event.sequence).limit(REPLAY_LIMIT + 1))).scalars().all()
        if len(rows) > REPLAY_LIMIT:
            await conn.queue.put({"type": "resync", "conversation_id": conv_s})
            continue
        for ev in rows:
            await conn.queue.put({"type": "event", "event": event_envelope(ev)})
