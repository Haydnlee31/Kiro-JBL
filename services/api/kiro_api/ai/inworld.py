"""Private family voice adapter. All network calls stay on the server; no recording or synthesis cache."""

from __future__ import annotations

import base64
import binascii
import io
import json
import uuid
import wave
from collections.abc import AsyncIterator
from importlib.resources import files
from typing import Literal
from urllib.parse import quote

import httpx

from ..config import Settings, get_settings
from ..core import invalid
from ..schemas import FAMILY_VOICE_SAMPLE_MAX_BYTES
from .adapters import AIUnavailable
from .voice import SAMPLE_RATE

BASE = "https://api.inworld.ai"
PREVIEW = {
    "en": "This is a preview of my AI companion voice. The companion is artificial intelligence.",
    "zh": "这是我的人工智能陪伴助手的声音试听。与您交谈的是人工智能。",
}


class EnrollmentRejected(AIUnavailable):
    """The provider refused the create request before enrollment."""


def voice_mode(settings: Settings) -> Literal["live", "fixture", "unavailable"]:
    if settings.ai_mode == "mock":
        return "fixture"
    return "live" if settings.inworld_api_key.strip() else "unavailable"


def enrollment_key(fixture: bool) -> str:
    return ("fixture-" if fixture else "kiro-") + uuid.uuid4().hex


def validated_wav(encoded: str) -> str:
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > FAMILY_VOICE_SAMPLE_MAX_BYTES:
            raise ValueError
        with wave.open(io.BytesIO(raw), "rb") as wav:
            n, hz = wav.getnframes(), wav.getframerate()
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getcomptype() != "NONE":
                raise ValueError
            if not (8000 <= hz <= 48000 and hz * 10 <= n <= hz * 30):
                raise ValueError
            pcm = wav.readframes(n)
            if len(pcm) != n * 2:
                raise ValueError
        # Strip unrelated tags/chunks; only a clean PCM WAV is ever sent for enrollment.
        return base64.b64encode(wav_bytes(pcm, hz)).decode("ascii")
    except (ValueError, EOFError, wave.Error, binascii.Error):
        raise invalid(
            "invalid_recording", "Record 10 to 30 seconds of mono PCM audio and try again."
        ) from None


def wav_bytes(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    data = io.BytesIO()
    with wave.open(data, "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(pcm)
    return data.getvalue()


def client(settings: Settings) -> httpx.AsyncClient:
    if not settings.inworld_api_key.strip() or settings.ai_mode != "live":
        raise AIUnavailable("Inworld is unavailable")
    return httpx.AsyncClient(
        base_url=BASE,
        headers={"Authorization": f"Basic {settings.inworld_api_key.strip()}"},
        timeout=httpx.Timeout(30.0, connect=5.0),
    )


def checked(response: httpx.Response) -> dict:
    if not response.is_success:
        raise AIUnavailable(f"Inworld returned HTTP {response.status_code}")
    value = response.json()
    if not isinstance(value, dict):
        raise AIUnavailable("Invalid Inworld response")
    return value


async def clone_voice(key: str, sample: str, language: str, settings: Settings) -> str:
    async with client(settings) as http:
        response = await http.post(
            "/voices/v1/voices:clone",
            json={
                "displayName": key,
                "languageCode": "zh-CN" if language == "zh" else "en-US",
                "voiceSamples": [{"audioData": sample}],
            },
        )
        if response.status_code in (400, 401, 403, 404, 405, 413, 415, 422):
            raise EnrollmentRejected("Inworld declined the enrollment")
        reply = checked(response)
    voice = reply.get("voice")
    if not isinstance(voice, dict):
        raise AIUnavailable("Inworld did not confirm the clone")
    voice_id = voice.get("voiceId")
    if (
        not isinstance(voice_id, str)
        or "__" not in voice_id
        or len(voice_id) > 300
        or voice.get("source") != "IVC"
        or voice.get("displayName", key) != key
        or voice.get("owned") is False
    ):
        raise AIUnavailable("Inworld did not confirm the clone")
    return voice_id


async def remove_clone(key: str, voice_id: str | None, settings: Settings) -> bool:
    """True on a confirmed delete (including already absent by ID). False on a speculative lookup miss."""
    if key.startswith("fixture-"):
        return True
    async with client(settings) as http:
        if not voice_id:
            # A create may have reached Inworld even if the connection broke before returning its ID.
            # Each enrollment has an unguessable, non-identifying display name.
            # display_name can be sorted but cannot be filtered. Apply the exact unguessable
            # enrollment name locally, within the authenticated workspace's own custom IVCs.
            params = {"filter": 'source = "IVC" AND owned = "true"', "pageSize": 100}
            matches = set()
            seen_pages = set()
            while True:
                page = checked(await http.get("/voices/v1/voices", params=params))
                matches.update(
                    v["voiceId"]
                    for v in page.get("voices", [])
                    if isinstance(v, dict)
                    and v.get("displayName") == key
                    and v.get("source") == "IVC"
                    and v.get("owned") is not False
                    and isinstance(v.get("voiceId"), str)
                    and "__" in v["voiceId"]
                )
                cursor = page.get("nextPageToken")
                if not cursor:
                    break
                if not isinstance(cursor, str) or cursor in seen_pages:
                    raise AIUnavailable("Invalid Inworld catalog pagination")
                seen_pages.add(cursor)
                params["pageToken"] = cursor
            if not matches:
                return False
        else:
            matches = [voice_id]
        for ident in matches:
            response = await http.delete(f"/voices/v1/voices/{quote(ident, safe='')}")
            if response.status_code != 404 and not response.is_success:
                raise AIUnavailable(f"Inworld deletion returned HTTP {response.status_code}")
    return True


class InworldVoice:
    name = "inworld:family"
    label = "Inworld"

    def __init__(self, ident: str, settings: Settings):
        self.ident, self.settings = ident, settings

    async def stream(self, text: str, language: str) -> AsyncIterator[bytes]:
        body = {
            "voiceId": self.ident,
            "modelId": self.settings.inworld_tts_model,
            "text": text,
            "language": "zh-CN" if language == "zh" else "en-US",
            "audioConfig": {"audioEncoding": "PCM", "sampleRateHertz": SAMPLE_RATE},
        }
        try:
            async with (
                client(self.settings) as http,
                http.stream("POST", "/tts/v1/voice:stream", json=body) as r,
            ):
                if not r.is_success:
                    raise AIUnavailable(f"Inworld speech returned HTTP {r.status_code}")
                pending = b""
                heard_audio = False
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if (
                        not isinstance(msg, dict)
                        or msg.get("error")
                        or not isinstance(msg.get("result"), dict)
                    ):
                        raise AIUnavailable("Inworld speech stream failed")
                    audio = (msg["result"]).get("audioContent")
                    if audio:
                        data = pending + base64.b64decode(audio, validate=True)
                        size = len(data) - len(data) % 2
                        if size:
                            heard_audio = True
                            yield data[:size]
                        pending = data[size:]
                if pending or not heard_audio:
                    raise AIUnavailable("No complete Inworld audio")
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise AIUnavailable("Inworld speech is unavailable") from None


def family_voice(voice_id: str | None, settings: Settings | None = None) -> InworldVoice | None:
    settings = settings or get_settings()
    if not voice_id or voice_id.startswith("fixture-") or voice_mode(settings) != "live":
        return None
    return InworldVoice(voice_id, settings)


async def preview(voice_id: str, language: str, settings: Settings) -> bytes:
    if voice_id.startswith("fixture-") and voice_mode(settings) == "fixture":
        sample = "family_voice_preview_zh.wav" if language == "zh" else "family_voice_preview.wav"
        return (files("kiro_api") / "assets" / sample).read_bytes()
    voice = family_voice(voice_id, settings)
    if voice is None:
        raise AIUnavailable("Voice preview unavailable")
    pcm = b"".join([chunk async for chunk in voice.stream(PREVIEW[language], language)])
    if not pcm:
        raise AIUnavailable("No preview audio received")
    return wav_bytes(pcm)
