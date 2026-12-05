"""Signed media tokens, WebRTC fallback signaling relay, and real-time voice/assist WebSockets.

Replaces LiveKit completely for the Pure Firebase architecture:
- Human-to-human call audio runs peer-to-peer over WebRTC (signaled via Firestore when configured, or via
  `/v1/ws/rtc/{room}` as a zero-config local/test fallback).
- Live call captions & private gender-matched interpreter audio run over `/v1/ws/call-assist/{call_id}`, using
  per-speaker `EnergyVAD` + `GeminiLiveASR` (`gemini-3.5-transcribe-live`) and `GeminiVoice`
  (`gemini-3.8-flash-lite-tts`, 24 kHz PCM16).
- Kiro Companion voice runs over `/v1/ws/companion-voice/{session_id}`, using `GeminiLiveASR` + `GeminiCompanionBrain`
  (`gemini-4-neon`, with deterministic pre/post safety guards) + `GeminiVoice` (`gemini-3.8-flash-tts`, 24 kHz PCM16).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from dataclasses import dataclass, field

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from .ai.adapters import AIUnavailable, warm_connection
from .ai.voice import SAMPLE_RATE, companion_voice, interpreter_voice
from .config import get_settings
from .db import session_scope
from .domain import companion as C
from .domain import transcripts as T
from .domain.calls import on_participant
from .languages import ASR_LANGUAGE_CODES, text_language
from .models import Call, CompanionSession, Translation, User
from .serial import interpreter_active_for

log = logging.getLogger("kiro.rtc")
router = APIRouter(tags=["rtc"])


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
        raw_b64, sig_b64 = token.split(".", 1)
        raw = _b64d(raw_b64)
        sig = _b64d(sig_b64)
        expected = hmac.new(s.session_secret.encode("utf-8"), raw, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(raw.decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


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


class RTCHub:
    """Tracks open signaling & voice/assist sockets per room so rooms can be cleanly retired."""

    def __init__(self) -> None:
        self.signaling: dict[str, dict[str, _PeerConn]] = {}
        self.assist: dict[uuid.UUID, dict[str, _AssistConn]] = {}
        self.companion: dict[str, set[WebSocket]] = {}

    async def retire_room(self, room: str) -> None:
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
        if room.startswith("call-"):
            try:
                cid = uuid.UUID(room[len("call-"):])
                conns = self.assist.pop(cid, {})
                for c in conns.values():
                    if c.interp_task:
                        c.interp_task.cancel()
                    try:
                        await c.ws.close(code=1000, reason="call_ended")
                    except Exception:
                        pass
            except ValueError:
                pass

    async def play_interpreter_for_call(
        self,
        call_id: uuid.UUID,
        speaker_user_id: uuid.UUID,
        translated_text: str,
        target_language: str,
    ) -> None:
        """Stream verbatim Gemini 3.8 Flash-Lite TTS audio privately to opted-in listeners (never the speaker)."""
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
            replicated_id = speaker.replicated_voice_id if speaker else None
        if not active_listeners:
            return
        voice = interpreter_voice(get_settings(), gender, replicated_voice_id=replicated_id)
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
        except (AIUnavailable, Exception) as e:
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
    if claims is None or claims.get("room") != room:
        await ws.close(code=4401)
        return
    identity = str(claims["identity"])
    name = str(claims.get("name") or identity)
    await ws.accept()

    peers = rtc_hub.signaling.setdefault(room, {})
    existing = [{"identity": p.identity, "name": p.name} for p in peers.values() if p.identity != identity]
    peers[identity] = _PeerConn(identity=identity, name=name, ws=ws)

    # Notify call state machine that this human joined the room.
    try:
        async with session_scope() as db:
            await on_participant(db, room, identity, True)
            await db.commit()
    except Exception:
        log.exception("on_participant join error")

    try:
        await ws.send_json({"type": "peers", "peers": existing, "self": {"identity": identity, "name": name}})
        for other_id, peer in list(peers.items()):
            if other_id != identity:
                try:
                    await peer.ws.send_json({"type": "peer_joined", "identity": identity, "name": name})
                except Exception:
                    pass

        while True:
            msg = await ws.receive_json()
            mtype = msg.get("type")
            if mtype == "ping":
                await ws.send_json({"type": "pong"})
                continue
            target = msg.get("to")
            envelope = {**msg, "from": identity, "fromName": name}
            if target and target in peers:
                try:
                    await peers[target].ws.send_json(envelope)
                except Exception:
                    pass
            else:
                for other_id, peer in list(peers.items()):
                    if other_id != identity:
                        try:
                            await peer.ws.send_json(envelope)
                        except Exception:
                            pass
    except WebSocketDisconnect:
        pass
    finally:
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
                await db.commit()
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
        if call is None or user_id not in (call.caller_user_id, call.callee_user_id):
            await ws.close(code=4404)
            return
        room = call.room_name
        speaker_lang = call.patient_language if role == "patient" else call.staff_language
        listener_lang = call.staff_language if role == "patient" else text_language(call.patient_language)

    await ws.accept()
    conn = _AssistConn(user_id=user_id, role=role, ws=ws)
    rtc_hub.assist.setdefault(call_id, {})[str(user_id)] = conn
    await warm_connection()

    from kiro_worker.asr import GeminiLiveASR, MockASR
    from kiro_worker.vad import EnergyVAD, VADConfig

    s = get_settings()
    end_ms = s.vad_patient_end_silence_ms if role == "patient" else s.vad_staff_end_silence_ms
    vad = EnergyVAD(VADConfig(end_silence_ms=end_ms, pause_ms=0))
    seg_by_key: dict[str, uuid.UUID] = {}
    current_key: str | None = None
    asr = None
    provider_name = "gemini-live" if s.live_ai_configured else "mock"
    consent_cached = False
    consent_checked_at = 0.0

    async def _both_consented() -> bool:
        nonlocal consent_cached, consent_checked_at
        now_t = time.monotonic()
        if now_t - consent_checked_at < 1.0:
            return consent_cached
        async with session_scope() as db:
            c = await db.get(Call, call_id)
            consent_cached = bool(
                c and c.patient_consent and c.staff_consent and c.status in ("accepted", "active", "reconnecting")
            )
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
                if tr and tr.status == "ready" and tr.text:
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

    if s.live_ai_configured:
        asr = GeminiLiveASR(
            s.gemini_api_key,
            s.gemini_transcription_model,
            [ASR_LANGUAGE_CODES.get(speaker_lang, "en")],
            _on_partial,
            _on_final,
            _on_fail,
        )
    else:
        asr = MockASR(speaker_lang, _on_partial, _on_final, _on_fail, role)

    asr_started = False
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
                        if asr_started:
                            await asr.commit()
                    elif data.get("type") == "presence" and "joined" in data:
                        async with session_scope() as db:
                            await on_participant(db, room, identity, bool(data["joined"]))
                            await db.commit()
                except Exception:
                    pass
                continue
            pcm = msg.get("bytes")
            if not pcm:
                continue
            if not await _both_consented():
                continue
            if not asr_started:
                try:
                    await asr.start()
                    asr_started = True
                except Exception as e:
                    log.warning("assist ASR start failed: %s", type(e).__name__)
                    continue

            events = vad.process(pcm)
            if vad.in_speech:
                voiced_ms += int(len(pcm) / 2 / SAMPLE_RATE * 1000)
                if voiced_ms >= 300 and conn.interp_task and not conn.interp_task.done():
                    conn.barge_event.set()
                    conn.interp_task.cancel()
            else:
                voiced_ms = 0

            for ev in events:
                if ev.kind == "start":
                    key = str(uuid.uuid4())
                    try:
                        seg_id = await T.open_segment(call_id, user_id, role, None, speaker_lang, provider_name)
                    except Exception:
                        log.exception("assist open_segment failed")
                        seg_id = None
                    if seg_id is not None:
                        current_key = key
                        seg_by_key[key] = seg_id
                        await asr.begin(key)
                elif ev.kind == "audio" and ev.pcm:
                    await asr.append(ev.pcm)
                elif ev.kind == "end":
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
    finally:
        if conn.interp_task:
            conn.interp_task.cancel()
        if asr is not None:
            await asr.close()
        conns = rtc_hub.assist.get(call_id, {})
        if conns.get(str(user_id)) is conn:
            conns.pop(str(user_id), None)
        if not conns:
            rtc_hub.assist.pop(call_id, None)


# ---------------------------------------------------------------- Companion Voice WS (Gemini Live ASR + Gemini 3.8 TTS)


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
        if sess is None or sess.status != "active":
            await ws.close(code=4404)
            return
        lang = sess.language

    await ws.accept()
    rtc_hub.companion.setdefault(room, set()).add(ws)
    asyncio.create_task(warm_connection())
    await ws.send_json({"type": "agent_ready", "session_id": str(session_id)})

    from kiro_worker.asr import GeminiLiveASR, MockASR
    from kiro_worker.vad import EnergyVAD, VADConfig

    s = get_settings()
    vad = EnergyVAD(VADConfig(end_silence_ms=s.companion_turn_silence_ms, pause_ms=0))
    speaking_task: asyncio.Task | None = None
    barge_event = asyncio.Event()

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

    if s.live_ai_configured:
        asr = GeminiLiveASR(
            s.gemini_api_key,
            s.gemini_transcription_model,
            [ASR_LANGUAGE_CODES.get(lang, "en")],
            _on_partial,
            _on_final,
            _on_fail,
        )
    else:
        asr = MockASR(lang, _on_partial, _on_final, _on_fail, "patient")

    # Eagerly open Gemini Live ASR on WebSocket connect so turn 1 has zero WebSocket cold-start latency.
    asr_started = False
    try:
        await asr.start()
        asr_started = True
    except Exception as e:
        log.warning("companion eager ASR start failed (%s); will retry on speech", type(e).__name__)
    try:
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
                        if asr_started:
                            await asr.commit()
                except Exception:
                    pass
                continue
            pcm = msg.get("bytes")
            if not pcm:
                continue
            if not asr_started:
                await asr.start()
                asr_started = True
            for ev in vad.process(pcm):
                if ev.kind == "start":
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
    finally:
        if speaking_task:
            speaking_task.cancel()
        await asr.close()
        sockets = rtc_hub.companion.get(room)
        if sockets:
            sockets.discard(ws)
            if not sockets:
                rtc_hub.companion.pop(room, None)
