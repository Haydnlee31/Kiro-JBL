"""Signed media tokens, direct WebRTC signaling and provider-scoped voice and caption sockets."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai.routing import clinic_settings
from .ai.voice import SAMPLE_RATE, companion_voice, interpreter_voice
from .auth import conversation_scope, enabled_account
from .config import Settings, get_settings, use_settings
from .db import session_scope
from .domain import companion as C
from .domain import transcripts as T
from .domain.calls import LIVEKIT_PREFIX, can_join, on_participant, set_presence
from .languages import text_language
from .models import CALL_TERMINAL, AuthSession, Call, CompanionSession, Conversation, Translation, User
from .schemas import StunServer, TurnServer
from .serial import interpreter_active_for

log = logging.getLogger("kiro.rtc")
router = APIRouter(tags=["rtc"])


def ice_servers(settings: Settings) -> list[TurnServer | StunServer]:
    servers: list[TurnServer | StunServer] = []
    if settings.stun_urls:
        servers.append(StunServer(urls=settings.stun_urls))
    if settings.turn_urls:
        expires = int(time.time()) + settings.call_max_minutes * 60 + settings.reconnect_grace_s + 60
        username = f"{expires}:{secrets.token_hex(12)}"
        key = settings.webrtc_turn_secret.get_secret_value().encode()
        digest = hmac.digest(key, username.encode(), "sha1")
        servers.append(TurnServer(urls=settings.turn_urls, username=username,
                                  credential=base64.b64encode(digest).decode()))
    return servers


# ---------------------------------------------------------------- HMAC media tokens


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def mint_media_token(room: str, identity: str, name: str, metadata: dict, ttl_s: int) -> str:
    s = get_settings()
    payload = {
        "room": room,
        "identity": identity,
        "name": name,
        "metadata": metadata,
        "exp": int(time.time()) + ttl_s,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(s.session_secret.encode("utf-8"), raw, hashlib.sha256).digest()
    return f"{_b64e(raw)}.{_b64e(sig)}"


def verify_media_token(token: str) -> dict | None:
    s = get_settings()
    try:
        if len(token) > 4096:
            return None
        raw_b64, sig_b64 = token.split(".", 1)
        raw = _b64d(raw_b64)
        sig = _b64d(sig_b64)
        expected = hmac.new(s.session_secret.encode("utf-8"), raw, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expected) or _b64e(sig) != sig_b64 or _b64e(raw) != raw_b64:
            return None
        data = json.loads(raw.decode("utf-8"))
        if int(data.get("exp", 0)) <= int(time.time()) or not isinstance(data.get("metadata"), dict):
            return None
        return data
    except Exception:
        return None


async def _media_user(db: AsyncSession, ws: WebSocket, user_id: uuid.UUID, metadata: dict) -> User | None:
    try:
        session_id = uuid.UUID(str(metadata.get("session_id")))
    except ValueError:
        return None
    origin = ws.headers.get("origin")
    if origin and origin not in get_settings().allowed_origins:
        return None
    user = await db.scalar(select(User).join(AuthSession, User.id == AuthSession.user_id).where(
        User.id == user_id, AuthSession.id == session_id, AuthSession.expires_at > datetime.now(UTC),
    ))
    if not user or not enabled_account(user) or user.role != metadata.get("role"):
        return None
    ws.state.session_id = session_id
    return user


# ---------------------------------------------------------------- active room registry


@dataclass
class _PeerConn:
    identity: str
    name: str
    ws: WebSocket


@dataclass
class _AssistConn:
    user_id: uuid.UUID
    role: str
    ws: WebSocket
    interp_task: asyncio.Task | None = None
    barge_event: asyncio.Event = field(default_factory=asyncio.Event)
    stop_capture: Callable[[], Awaitable[None]] | None = None


@dataclass
class AudioBudget:
    remaining: float = 5.0
    updated: float = field(default_factory=time.monotonic)

    def accepts(self, pcm: bytes) -> bool:
        now = time.monotonic()
        self.remaining = min(5.0, self.remaining + 1.25 * (now - self.updated)) - len(pcm) / (2 * SAMPLE_RATE)
        self.updated = now
        return len(pcm) <= 12000 and len(pcm) % 2 == 0 and self.remaining >= 0


def _active_voice_rooms():
    return select(CompanionSession.room_name).where(
        CompanionSession.status == "active", CompanionSession.mode == "voice",
        CompanionSession.family_agent_id.is_(None), CompanionSession.family_link_id.is_(None),
    )


async def _voice_active(session_id: uuid.UUID, auth_session_id: uuid.UUID) -> bool:
    async with session_scope() as db:
        return bool(await db.scalar(
            _active_voice_rooms()
            .join(User, User.id == CompanionSession.user_id)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(CompanionSession.id == session_id, User.disabled_at.is_(None),
                   AuthSession.id == auth_session_id, AuthSession.expires_at > datetime.now(UTC))
        ))


class RTCHub:
    """Tracks open signaling & voice/assist sockets per room so rooms can be cleanly retired."""

    def __init__(self) -> None:
        self.signaling: dict[str, dict[str, _PeerConn]] = {}
        self.assist: dict[uuid.UUID, dict[str, _AssistConn]] = {}
        self.companion: dict[str, set[WebSocket]] = {}
        self.sessions: dict[WebSocket, uuid.UUID] = {}
        self.recognizers: set[WebSocket] = set()

    def claim_recognizer(self, socket: WebSocket) -> bool:
        if socket not in self.recognizers and len(self.recognizers) >= get_settings().max_ai_streams:
            return False
        self.recognizers.add(socket)
        return True

    async def close_revoked_sessions(self) -> None:
        sessions = self.sessions.copy()
        if not sessions:
            return
        async with session_scope() as db:
            active = set(await db.scalars(select(AuthSession.id).join(User).where(
                AuthSession.id.in_(set(sessions.values())), AuthSession.expires_at > datetime.now(UTC),
                User.disabled_at.is_(None),
            )))
        for socket, session_id in sessions.items():
            if session_id not in active and socket in self.sessions:
                with suppress(RuntimeError, WebSocketDisconnect, OSError):
                    await socket.close(code=4401, reason="session_ended")

    async def retire_finished_calls(self) -> None:
        if self.companion:
            rooms = set(self.companion)
            async with session_scope() as db:
                active = set(await db.scalars(_active_voice_rooms().where(CompanionSession.room_name.in_(rooms))))
            for room in rooms - active:
                await self.retire_room(room)
        if not self.assist and not self.signaling:
            return
        async with session_scope() as db:
            finished = (await db.execute(select(Call.id, Call.room_name).where(
                Call.status.in_(CALL_TERMINAL),
                or_(Call.id.in_(list(self.assist)), Call.room_name.in_(list(self.signaling))),
            ))).all()
        for call_id, room in finished:
            await self.retire_room(room, call_id)

    async def retire_room(self, room: str, call_id: uuid.UUID | None = None) -> None:
        peers = self.signaling.pop(room, {})
        for peer in peers.values():
            try:
                await peer.ws.close(code=1000, reason="room_closed")
            except Exception:
                pass
        comp_sockets = self.companion.pop(room, set())
        for ws in comp_sockets:
            try:
                await ws.close(code=1000, reason="room_closed")
            except Exception:
                pass
        if call_id is not None:
            for connection in self.assist.pop(call_id, {}).values():
                if connection.interp_task:
                    connection.interp_task.cancel()
                try:
                    await connection.ws.close(code=1000, reason="call_ended")
                except Exception:
                    pass

    async def silence(self, call_id: uuid.UUID, listener_id: uuid.UUID | None = None) -> None:
        for connection in list(self.assist.get(call_id, {}).values()):
            if listener_id and listener_id != connection.user_id:
                continue
            connection.barge_event.set()
            if connection.interp_task:
                connection.interp_task.cancel()
            if not listener_id and connection.stop_capture:
                await connection.stop_capture()

    async def play_interpreter_for_call(
        self,
        call_id: uuid.UUID,
        speaker_user_id: uuid.UUID,
        translated_text: str,
        target_language: str,
    ) -> None:
        """Send stock interpreter audio privately to opted-in listeners, never the speaker."""
        conns = self.assist.get(call_id)
        if not conns or not translated_text.strip():
            return
        async with session_scope() as db:
            call = await db.get(Call, call_id)
            if call is None:
                return
            active_listeners = set(interpreter_active_for(call))
            speaker = await db.get(User, speaker_user_id)
            gender = speaker.voice_gender if speaker else None
        if not active_listeners:
            return
        voice = interpreter_voice(get_settings(), gender)
        if voice is None:
            return

        for listener_uid, conn in list(conns.items()):
            if listener_uid == str(speaker_user_id) or listener_uid not in active_listeners:
                continue
            if conn.interp_task and not conn.interp_task.done():
                conn.barge_event.set()
                conn.interp_task.cancel()
            conn.barge_event.clear()
            conn.interp_task = asyncio.create_task(
                self._stream_tts_to_socket(conn, voice, translated_text, target_language)
            )

    async def _stream_tts_to_socket(self, conn: _AssistConn, voice, text: str, language: str) -> None:
        try:
            await conn.ws.send_json({"type": "interpreter_start", "language": language})
            async for chunk in voice.stream(text, language):
                if conn.barge_event.is_set():
                    break
                await conn.ws.send_bytes(chunk)
            await conn.ws.send_json({"type": "interpreter_end"})
        except asyncio.CancelledError:
            try:
                await conn.ws.send_json({"type": "interpreter_stop"})
            except Exception:
                pass
            raise
        except Exception as e:
            log.info("interpreter stream ended: %s", type(e).__name__)
            try:
                await conn.ws.send_json({"type": "interpreter_end"})
            except Exception:
                pass


rtc_hub = RTCHub()


# ---------------------------------------------------------------- WebRTC Signaling Relay WS (local/fallback)


@router.websocket("/v1/ws/rtc/{room}")
async def ws_rtc_signaling(ws: WebSocket, room: str, token: str = ""):
    claims = verify_media_token(token)
    if (claims is None or claims.get("room") != room or room.startswith(LIVEKIT_PREFIX)
            or get_settings().call_media_provider != "webrtc"):
        await ws.close(code=4401)
        return
    meta = claims.get("metadata") or {}
    identity = str(claims.get("identity", ""))
    if not identity.startswith("user:") or "companion_session_id" in meta:
        await ws.close(code=4403)
        return
    try:
        call_id = uuid.UUID(str(meta.get("call_id")))
        user_id = uuid.UUID(identity.removeprefix("user:"))
    except ValueError:
        await ws.close(code=4403)
        return
    async with session_scope() as db:
        call = await db.get(Call, call_id, with_for_update=True)
        if call is None or call.room_name != room or not can_join(call, user_id):
            await ws.close(code=4403)
            return
        user = await _media_user(db, ws, user_id, meta)
        if user is None or not await db.scalar(
            conversation_scope(user).with_only_columns(Conversation.id).where(Conversation.id == call.conversation_id)
        ):
            await ws.close(code=4403)
            return
        name = user.display_name
        await ws.accept()
        await set_presence(db, call, call.caller_in_room or user_id == call.caller_user_id,
                           call.callee_in_room or user_id == call.callee_user_id)

    peers = rtc_hub.signaling.setdefault(room, {})
    existing = [{"identity": p.identity, "name": p.name} for p in peers.values() if p.identity != identity]
    previous = peers.get(identity)
    peers[identity] = _PeerConn(identity=identity, name=name, ws=ws)
    rtc_hub.sessions[ws] = ws.state.session_id

    try:
        if previous:
            await previous.ws.close(code=1000, reason="reconnected")
        await ws.send_json({"type": "peers", "peers": existing, "self": {"identity": identity, "name": name}})
        for other_id, peer in list(peers.items()):
            if other_id != identity:
                try:
                    await peer.ws.send_json({"type": "peer_joined", "identity": identity, "name": name})
                except Exception:
                    pass

        while True:
            raw = await ws.receive_text()
            if len(raw) > 65536:
                await ws.close(code=1009)
                return
            msg = json.loads(raw)
            if not isinstance(msg, dict):
                await ws.close(code=1003)
                return
            mtype = msg.get("type")
            if mtype == "ping":
                await ws.send_json({"type": "pong"})
                continue
            if mtype not in ("offer", "answer", "ice"):
                continue
            target = msg.get("to")
            key = "candidate" if mtype == "ice" else "sdp"
            if not isinstance(msg.get(key), dict) or target == identity:
                continue
            envelope = {"type": mtype, key: msg[key], "from": identity, "fromName": name}
            if isinstance(target, str) and target in peers:
                try:
                    await peers[target].ws.send_json(envelope)
                except Exception:
                    pass
            elif target is None:
                for other_id, peer in list(peers.items()):
                    if other_id != identity:
                        try:
                            await peer.ws.send_json(envelope)
                        except Exception:
                            pass
    except WebSocketDisconnect:
        pass
    except (json.JSONDecodeError, KeyError):
        await ws.close(code=1003)
    finally:
        rtc_hub.sessions.pop(ws, None)
        cur = rtc_hub.signaling.get(room, {})
        if cur.get(identity) and cur[identity].ws is ws:
            cur.pop(identity, None)
            if not cur:
                rtc_hub.signaling.pop(room, None)
            for peer in list(cur.values()):
                try:
                    await peer.ws.send_json({"type": "peer_left", "identity": identity})
                except Exception:
                    pass
            try:
                async with session_scope() as db:
                    await on_participant(db, room, identity, False)
            except Exception:
                log.exception("on_participant leave error")


# ---------------------------------------------------------------- Call Assist WS (per-speaker ASR + private interpreter)


@router.websocket("/v1/ws/call-assist/{call_id}")
async def ws_call_assist(ws: WebSocket, call_id: uuid.UUID, token: str = ""):
    claims = verify_media_token(token)
    if claims is None:
        await ws.close(code=4401)
        return
    meta = claims.get("metadata") or {}
    if meta.get("call_id") != str(call_id):
        await ws.close(code=4403)
        return
    identity = str(claims["identity"])
    if not identity.startswith("user:"):
        await ws.close(code=4403)
        return
    user_id = uuid.UUID(identity.split(":", 1)[1])
    role = str(meta.get("role") or "patient")

    async with session_scope() as db:
        call = await db.get(Call, call_id)
        if (call is None or claims.get("room") != call.room_name or not can_join(call, user_id)
                or call.room_name.startswith(LIVEKIT_PREFIX) != (get_settings().call_media_provider == "livekit")):
            await ws.close(code=4404)
            return
        user = await _media_user(db, ws, user_id, meta)
        if not user or user.role != role or not await db.scalar(
            conversation_scope(user).with_only_columns(Conversation.id).where(Conversation.id == call.conversation_id)
        ):
            await ws.close(code=4403)
            return
        settings = await clinic_settings(db, user.org_id)
        speaker_lang = call.patient_language if role == "patient" else call.staff_language
        listener_lang = call.staff_language if role == "patient" else text_language(call.patient_language)

    with use_settings(settings):
        rtc_hub.sessions[ws] = ws.state.session_id
        try:
            await _run_assist(ws, call_id, user_id, role, speaker_lang, listener_lang)
        finally:
            rtc_hub.recognizers.discard(ws)
            rtc_hub.sessions.pop(ws, None)


async def _run_assist(
    ws: WebSocket, call_id: uuid.UUID, user_id: uuid.UUID, role: str,
    speaker_lang: str, listener_lang: str,
) -> None:
    await ws.accept()
    conn = _AssistConn(user_id=user_id, role=role, ws=ws)
    previous = rtc_hub.assist.get(call_id, {}).get(str(user_id))
    rtc_hub.assist.setdefault(call_id, {})[str(user_id)] = conn
    if previous:
        with suppress(RuntimeError, WebSocketDisconnect, OSError):
            await previous.ws.close(code=1000, reason="reconnected")

    from kiro_worker.asr import speech_recognizer
    from kiro_worker.vad import EnergyVAD, VADConfig

    s = get_settings()
    end_ms = s.vad_patient_end_silence_ms if role == "patient" else s.vad_staff_end_silence_ms
    vad = EnergyVAD(VADConfig(end_silence_ms=end_ms, pause_ms=0))
    seg_by_key: dict[str, uuid.UUID] = {}
    current_key: str | None = None
    asr = None
    consent_cached = False
    consent_checked_at = 0.0
    capture_version = 0
    capture_epoch = 0
    budget = AudioBudget()

    async def _stop_capture() -> None:
        nonlocal asr, vad, current_key, consent_checked_at, consent_cached, capture_epoch
        capture_epoch += 1
        consent_cached, consent_checked_at = False, 0.0
        seg_by_key.clear()
        vad = EnergyVAD(vad.cfg)
        current_key = None
        previous_asr, asr = asr, None
        if previous_asr:
            rtc_hub.recognizers.discard(ws)
            await previous_asr.close()

    conn.stop_capture = _stop_capture

    async def _both_consented() -> bool:
        nonlocal consent_cached, consent_checked_at, capture_version
        epoch = capture_epoch
        now_t = time.monotonic()
        if now_t - consent_checked_at < 1.0:
            return consent_cached
        async with session_scope() as db:
            c = await db.get(Call, call_id)
            if epoch != capture_epoch:
                return False
            consent_cached = bool(
                c and c.patient_consent and c.staff_consent and c.status in ("accepted", "active", "reconnecting")
            )
            if consent_cached:
                capture_version = c.version
        consent_checked_at = now_t
        return consent_cached

    async def _on_partial(key: str, text: str) -> None:
        seg_id = seg_by_key.get(key)
        if seg_id is None:
            return
        try:
            await T.update_partial(seg_id, text)
        except Exception:
            log.exception("assist partial update failed")

    async def _on_final(key: str, text: str, provider_item_id: str | None) -> None:
        seg_id = seg_by_key.pop(key, None)
        if seg_id is None:
            return
        try:
            finalized = await T.finalize_segment(seg_id, text.strip(), provider_item_id=provider_item_id)
            if not finalized:
                return

            async def _on_translation_ready() -> None:
                async with session_scope() as db:
                    tr = (
                        await db.execute(
                            select(Translation).where(
                                Translation.source_kind == "segment",
                                Translation.source_id == seg_id,
                                Translation.target_language == listener_lang,
                            )
                        )
                    ).scalar_one_or_none()
                if tr and tr.status == "ready" and tr.text and not tr.clarification_needed and not tr.uncertain_spans:
                    await rtc_hub.play_interpreter_for_call(call_id, user_id, tr.text, listener_lang)

            await T.translate_segment(seg_id, on_ready=_on_translation_ready)
        except Exception:
            log.exception("assist final handling failed")

    async def _on_fail(key: str, reason: str) -> None:
        seg_id = seg_by_key.pop(key, None)
        if seg_id is not None:
            try:
                await T.fail_segment(seg_id, reason)
            except Exception:
                log.exception("assist fail segment failed")

    voiced_ms = 0
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("text"):
                try:
                    data = json.loads(msg["text"])
                    if data.get("type") == "barge_in":
                        conn.barge_event.set()
                        if conn.interp_task:
                            conn.interp_task.cancel()
                    elif data.get("type") == "commit_turn":
                        # Manual "Done speaking" trigger: close current VAD utterance and force-commit ASR immediately.
                        vad.in_speech = False
                        vad._above_ms = 0
                        vad._silence_ms = 0
                        vad._paused = False
                        if asr and await _both_consented():
                            await asr.commit()
                except Exception:
                    pass
                continue
            pcm = msg.get("bytes")
            if not pcm:
                continue
            if not budget.accepts(pcm):
                await ws.close(code=1009, reason="invalid_pcm_frame")
                break
            if not await _both_consented():
                continue
            epoch = capture_epoch
            if asr is None:
                if not rtc_hub.claim_recognizer(ws):
                    await ws.close(code=1013, reason="voice_capacity")
                    break
                recognizer = speech_recognizer(s, speaker_lang, role, _on_partial, _on_final, _on_fail)
                try:
                    async with asyncio.timeout(s.ai_timeout_s):
                        await recognizer.start()
                    if epoch != capture_epoch or not await _both_consented():
                        continue
                    asr = recognizer
                finally:
                    if asr is None:
                        rtc_hub.recognizers.discard(ws)
                        await recognizer.close()

            events = vad.process(pcm)
            if vad.in_speech:
                voiced_ms += int(len(pcm) / 2 / SAMPLE_RATE * 1000)
                if voiced_ms >= 300 and conn.interp_task and not conn.interp_task.done():
                    conn.barge_event.set()
                    conn.interp_task.cancel()
            else:
                voiced_ms = 0

            for ev in events:
                if epoch != capture_epoch:
                    break
                if ev.kind == "start":
                    key = str(uuid.uuid4())
                    try:
                        seg_id = await T.open_segment(call_id, user_id, role, None, speaker_lang, asr.name,
                                                      capture_version=capture_version)
                    except Exception:
                        log.exception("assist open_segment failed")
                        seg_id = None
                    if seg_id is not None and epoch == capture_epoch:
                        current_key = key
                        seg_by_key[key] = seg_id
                        await asr.begin(key)
                elif ev.kind == "audio" and ev.pcm and current_key is not None:
                    await asr.append(ev.pcm)
                elif ev.kind == "end" and current_key is not None:
                    current_key = None
                    await asr.commit()
                elif ev.kind == "discard":
                    if current_key is not None:
                        discarded_id = seg_by_key.pop(current_key, None)
                        current_key = None
                        if discarded_id is not None:
                            try:
                                await T.finalize_segment(discarded_id, "")
                            except Exception:
                                pass
                    await asr.discard()
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.warning("Assist interrupted: %s", type(exc).__name__)
        await ws.close(code=1011, reason="transcription_unavailable")
    finally:
        if conn.interp_task:
            conn.interp_task.cancel()
        if asr is not None:
            await asr.close()
        for pending_key in list(seg_by_key):
            await _on_fail(pending_key, "transcription_interrupted")
        conns = rtc_hub.assist.get(call_id, {})
        if conns.get(str(user_id)) is conn:
            conns.pop(str(user_id), None)
        if not conns:
            rtc_hub.assist.pop(call_id, None)


@router.websocket("/v1/ws/companion-voice/{session_id}")
async def ws_companion_voice(ws: WebSocket, session_id: uuid.UUID, token: str = ""):
    claims = verify_media_token(token)
    if claims is None:
        await ws.close(code=4401)
        return
    meta = claims.get("metadata") or {}
    if meta.get("companion_session_id") != str(session_id):
        await ws.close(code=4403)
        return
    room = str(claims["room"])

    async with session_scope() as db:
        sess = await db.get(CompanionSession, session_id)
        if (sess is None or sess.status != "active" or sess.mode != "voice" or sess.family_agent_id is not None
                or sess.family_link_id is not None
                or sess.room_name != room or claims.get("identity") != f"user:{sess.user_id}"):
            await ws.close(code=4404)
            return
        user = await _media_user(db, ws, sess.user_id, meta)
        if not user or user.role != "patient" or user.patient_id != sess.patient_id:
            await ws.close(code=4403)
            return
        settings = await clinic_settings(db, user.org_id)
        lang = sess.language

    if not settings.companion_enabled or (settings.ai_mode == "live" and not settings.live_ai_configured):
        await ws.close(code=4403)
        return
    with use_settings(settings):
        if rtc_hub.companion.get(room):
            await ws.close(code=4409, reason="voice_in_use")
            return
        if not rtc_hub.claim_recognizer(ws):
            await ws.close(code=1013, reason="voice_capacity")
            return
        rtc_hub.companion[room] = {ws}
        rtc_hub.sessions[ws] = ws.state.session_id
        try:
            await _run_companion(ws, session_id, lang)
        finally:
            if ws in rtc_hub.companion.get(room, set()):
                rtc_hub.companion.pop(room, None)
            rtc_hub.recognizers.discard(ws)
            rtc_hub.sessions.pop(ws, None)


async def _run_companion(ws: WebSocket, session_id: uuid.UUID, lang: str) -> None:
    await ws.accept()

    from kiro_worker.asr import speech_recognizer
    from kiro_worker.vad import EnergyVAD, VADConfig

    s = get_settings()
    vad = EnergyVAD(VADConfig(end_silence_ms=s.companion_turn_silence_ms, pause_ms=0))
    speaking_task: asyncio.Task | None = None
    barge_event = asyncio.Event()
    budget = AudioBudget()

    async def _speak_reply(reply_text: str, reply_lang: str) -> None:
        voice = companion_voice(s, reply_lang)
        if voice is None or not reply_text.strip():
            return
        barge_event.clear()
        try:
            await ws.send_json({"type": "speaking_start"})
            async for chunk in voice.stream(reply_text, reply_lang):
                if barge_event.is_set():
                    break
                await ws.send_bytes(chunk)
            await ws.send_json({"type": "speaking_end"})
        except asyncio.CancelledError:
            try:
                await ws.send_json({"type": "speaking_stop"})
            except Exception:
                pass
            raise
        except Exception as e:
            log.warning("companion tts failed: %s", type(e).__name__)
            try:
                await ws.send_json({"type": "speaking_end"})
            except Exception:
                pass

    async def _on_partial(_key: str, _text: str) -> None:
        return None

    async def _on_final(_key: str, text: str, _item_id: str | None) -> None:
        nonlocal speaking_task
        if not text.strip():
            return
        try:
            out = await C.patient_says(session_id, text.strip(), "voice")
            if out is None:
                return
            _pturn, kturn, sess2, _checkin = out
            if speaking_task and not speaking_task.done():
                barge_event.set()
                speaking_task.cancel()
            speaking_task = asyncio.create_task(_speak_reply(kturn.text, sess2.language))
        except Exception:
            log.exception("companion voice turn failed")

    async def _on_fail(_key: str, reason: str) -> None:
        log.warning("companion asr failed: %s", reason)

    asr = speech_recognizer(s, lang, "patient", _on_partial, _on_final, _on_fail)
    try:
        async with asyncio.timeout(s.ai_timeout_s):
            await asr.start()
        await ws.send_json({"type": "agent_ready", "session_id": str(session_id)})
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("text"):
                try:
                    data = json.loads(msg["text"])
                    if data.get("type") == "barge_in" and speaking_task and not speaking_task.done():
                        barge_event.set()
                        speaking_task.cancel()
                    elif data.get("type") == "commit_turn":
                        # Manual "Done speaking" trigger: stop waiting on VAD silence and commit immediately.
                        vad.in_speech = False
                        vad._above_ms = 0
                        vad._silence_ms = 0
                        vad._paused = False
                        await asr.commit()
                except Exception:
                    pass
                continue
            pcm = msg.get("bytes")
            if not pcm:
                continue
            if not budget.accepts(pcm):
                await ws.close(code=1009, reason="invalid_pcm_frame")
                break
            for ev in vad.process(pcm):
                if ev.kind == "start":
                    if not await _voice_active(session_id, ws.state.session_id):
                        await ws.close(code=4401, reason="session_ended")
                        return
                    if speaking_task and not speaking_task.done():
                        barge_event.set()
                        speaking_task.cancel()
                    await asr.begin(str(uuid.uuid4()))
                elif ev.kind == "audio" and ev.pcm:
                    await asr.append(ev.pcm)
                elif ev.kind == "end":
                    await asr.commit()
                elif ev.kind == "discard":
                    await asr.discard()
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.warning("Companion interrupted: %s", type(exc).__name__)
        await ws.close(code=1011, reason="voice_unavailable")
    finally:
        if speaking_task:
            speaking_task.cancel()
            await asyncio.gather(speaking_task, return_exceptions=True)
        await asr.close()
