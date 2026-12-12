"""LiveKit human audio. Only authenticated RoomService observations drive presence."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from aiohttp import ClientError
from google.protobuf.message import DecodeError
from livekit import api
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from .config import get_settings
from .core import AppError
from .db import session_scope
from .domain.calls import LIVEKIT_PREFIX, OPEN_STATES, is_terminal, set_presence
from .models import Call
from .schemas import LiveKitMedia

log = logging.getLogger("kiro.livekit")
TRANSPORT_ERRORS = (api.ServerError, ClientError, DecodeError, OSError, ValueError, RuntimeError)
SYNC_ERRORS = (*TRANSPORT_ERRORS, SQLAlchemyError)


def _client() -> api.LiveKitAPI:
    settings = get_settings()
    return api.LiveKitAPI(settings.livekit_url, settings.livekit_api_key,
                          settings.livekit_api_secret.get_secret_value())


async def ensure_room(room: str) -> None:
    """CreateRoom is idempotent, including when both participants request access at once."""
    settings = get_settings()
    try:
        async with asyncio.timeout(5), _client() as client:
            created = await client.room.create_room(api.CreateRoomRequest(
                name=room, max_participants=2, empty_timeout=120,
                departure_timeout=max(30, settings.reconnect_grace_s),
            ))
            if created.name != room or created.max_participants != 2:
                raise RuntimeError("Unexpected room configuration")
    except TRANSPORT_ERRORS as error:
        log.warning("LiveKit room creation failed: %s", type(error).__name__)
        raise AppError(503, "media_unavailable", "Call audio is unavailable. Please try again.") from None


def credentials(room: str, caller: bool, ttl_s: int) -> LiveKitMedia:
    settings = get_settings()
    identity = "caller" if caller else "callee"
    token = (api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret.get_secret_value())
             .with_identity(identity)
             .with_ttl(timedelta(seconds=ttl_s))
             .with_grants(api.VideoGrants(
                 room=room, room_join=True, can_subscribe=True, can_publish=True,
                 can_publish_sources=["microphone"], can_publish_data=False, can_update_own_metadata=False,
             )).to_jwt())
    return LiveKitMedia(url=settings.livekit_url, token=token, identity=identity)


async def _delete(client: api.LiveKitAPI, room: str) -> None:
    try:
        await client.room.delete_room(api.DeleteRoomRequest(room=room))
    except api.ServerError as error:
        if error.code != api.ServerErrorCode.NOT_FOUND:
            raise


async def close_room(room: str) -> None:
    try:
        async with asyncio.timeout(5), _client() as client:
            await _delete(client, room)
    except TRANSPORT_ERRORS as error:
        log.warning("LiveKit deletion deferred to reconciliation: %s", type(error).__name__)


async def reconcile(client: api.LiveKitAPI) -> None:
    """Recheck open calls and retry deleting terminal rooms, including after restarts or token replays."""
    async with asyncio.timeout(5):
        listed = await client.room.list_rooms(api.ListRoomsRequest())
    rooms = {room.name for room in listed.rooms if room.name.startswith(LIVEKIT_PREFIX)}
    async with session_scope() as db:
        calls = (await db.execute(select(Call.id, Call.room_name, Call.status, Call.version).where(
            Call.room_name.startswith(LIVEKIT_PREFIX),
            or_(Call.status.in_(OPEN_STATES), Call.room_name.in_(rooms)),
        ))).all()

    slots = asyncio.Semaphore(5)

    async def sync_room(snapshot) -> None:
        room = snapshot.room_name
        try:
            async with slots, asyncio.timeout(5):
                if is_terminal(snapshot.status):
                    if room in rooms:
                        await _delete(client, room)
                    return
                active = set()
                if room in rooms:
                    people = await client.room.list_participants(api.ListParticipantsRequest(room=room))
                    active = {person.identity for person in people.participants
                              if person.state == api.ParticipantInfo.ACTIVE}
                async with session_scope() as db:
                    call = await db.scalar(select(Call).where(
                        Call.id == snapshot.id, Call.version == snapshot.version,
                    ).with_for_update())
                    if call:
                        await set_presence(db, call, "caller" in active, "callee" in active)
        except SYNC_ERRORS as error:
            log.warning("LiveKit room sync failed: %s", type(error).__name__)

    await asyncio.gather(*(sync_room(snapshot) for snapshot in calls))


async def monitor() -> None:
    async with _client() as client:
        while True:
            try:
                await reconcile(client)
            except SYNC_ERRORS as error:
                log.warning("LiveKit reconciliation unavailable: %s", type(error).__name__)
            await asyncio.sleep(3)
