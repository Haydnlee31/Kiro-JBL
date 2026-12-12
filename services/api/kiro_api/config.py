from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AnyHttpUrl, AnyWebsocketUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

ROOT = Path(__file__).resolve().parents[3]
AIProvider = Literal["gemini", "openai"]
AIJob = Literal["orchestrator", "draft", "translation", "companion", "decision", "transcription", "tts", "interpreter_tts"]


def async_database_url(value: str) -> str:
    raw = re.sub(r"^postgres(?:ql)?://", "postgresql+asyncpg://", value)
    if "sslmode=" not in raw:
        return raw
    url = make_url(raw)
    if "sslmode" not in url.query:
        return raw
    if "ssl" in url.query or not isinstance(url.query["sslmode"], str):
        raise ValueError("Set a single database TLS mode via ssl or sslmode.")
    url = url.difference_update_query(["sslmode"]).update_query_dict({"ssl": url.query["sslmode"]})
    return url.render_as_string(hide_password=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None if os.getenv("KIRO_IGNORE_DOTENV") == "1" else ROOT / ".env",
        extra="ignore", hide_input_in_errors=True,
    )

    app_env: Literal["development", "practice", "production"] = "development"
    practice_ttl_minutes: int = Field(default=120, ge=10, le=480)
    practice_max_active: int = Field(default=100, ge=1, le=10000)
    app_timezone: str = "Asia/Singapore"
    app_name: str = "Kiro"
    database_url: str = Field(default="postgresql+asyncpg://kiro:kiro@localhost:5433/kiro", repr=False)
    session_secret: str = Field(default="dev-insecure-change-me", repr=False)
    web_origin: str = "http://localhost:3000"
    extra_origins: str = ""  # comma separated, e.g. https://192.168.1.5:3443 for LAN testing
    api_base_url: str = "http://localhost:8000"
    # Public WebSocket base URL for browser voice assist and fallback WebRTC signaling (e.g. wss://<cloud-run-host>)
    ws_public_url: str = "ws://localhost:8000"

    ai_mode: Literal["mock", "live"] = "mock"
    ai_provider: AIProvider = "gemini"
    ai_provider_admin_emails: str = ""
    openai_api_key: str = Field(default="", repr=False)
    openai_orchestrator_model: str = "gpt-5.4-mini"
    openai_draft_model: str = "gpt-5.4-mini"
    openai_translation_model: str = "gpt-5.4-mini"
    openai_companion_model: str = "gpt-5.4-mini"
    openai_decision_model: str = "gpt-5.4-mini"
    openai_transcription_model: str = "gpt-live-transcribe"
    openai_tts_model: str = "gpt-realtime-2.1-mini"
    openai_interpreter_tts_model: str = "gpt-realtime-2.1-mini"
    openai_companion_voice: str = "marin"
    openai_interpreter_voice_female: str = "coral"
    openai_interpreter_voice_male: str = "cedar"
    openai_readaloud_voice: str = "marin"
    gemini_api_key: str = Field(default="", repr=False)
    # Main orchestrator: Gemini 4 Neon (insights, summaries, drafts, slot extraction)
    gemini_orchestrator_model: str = "gemini-4-neon"
    gemini_draft_model: str = "gemini-4-neon"
    # Ultra-low-latency real-time voice pathways (live call caption translation & Companion voice replies)
    gemini_translation_model: str = "gemini-3.5-flash-lite"
    gemini_companion_model: str = "gemini-3.5-flash-lite"
    gemini_translation_thinking_level: Literal["minimal", "low", "medium", "high"] = "minimal"
    gemini_orchestrator_thinking_level: Literal["minimal", "low", "medium", "high"] = "low"

    # Gemini Decisions API (v1beta, 0 output tokens) for fast intent gating & clinical risk triage
    decisions_api_enabled: bool = True
    gemini_decision_model: str = "gemini-decision-1"

    # Gemini Live API streaming transcription (per-speaker ASR)
    gemini_transcription_model: str = "gemini-transcribe-live-1"

    # Gemini 3.8 TTS (streaming 24 kHz PCM16 for live voices, WAV for approved message read-aloud)
    tts_enabled: bool = False
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_interpreter_tts_model: str = "gemini-3.8-flash-lite-tts"
    gemini_companion_voice: str = "Kore"
    gemini_interpreter_voice_female: str = "Aoede"
    gemini_interpreter_voice_male: str = "Charon"
    gemini_readaloud_voice: str = "Kore"

    # Kiro Companion (AI companion, separate from the human nurse line)
    companion_enabled: bool = True
    companion_tts_provider: Literal["auto", "gemini", "openai", "none"] = "auto"

    # Safety numbers shown by fixed (non-model) safety replies. Singapore defaults; verify before any real use.
    emergency_number: str = "995"
    crisis_line: str = "1767"
    crisis_line_name: str = "Samaritans of Singapore (SOS)"
    companion_quiet_start: str = "21:00"  # no nudges between quiet_start and quiet_end (local)
    companion_quiet_end: str = "08:00"

    # Read-back handshake + turn-taking (calls)
    readbacks_enabled: bool = False
    vad_patient_end_silence_ms: int = 1100  # older speakers pause mid-sentence; staff keep the default 800 ms
    vad_staff_end_silence_ms: int = 800
    vad_speculative_pause_ms: int = 400
    companion_fragment_silence_ms: int = 500
    companion_turn_silence_ms: int = 900
    companion_turn_max_silence_ms: int = 2000

    # Interpreter voice on nurse calls (private per-listener PCM stream over WebSocket)
    interpreter_enabled: bool = True
    interpreter_tts_provider: Literal["auto", "gemini", "openai", "none"] = "auto"
    interpreter_unknown_gender: Literal["female", "male"] = "female"
    interpreter_max_lag_s: float = 20.0

    scheduling_provider: Literal["mock", "local", "disabled"] = "mock"
    delivery_provider: Literal["in_app"] = "in_app"
    audio_recording_enabled: bool = False

    call_media_provider: Literal["webrtc", "livekit"] = "webrtc"
    webrtc_stun_urls: str = ""
    webrtc_turn_urls: str = ""
    webrtc_turn_secret: SecretStr = SecretStr("")
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: SecretStr = SecretStr("")
    livekit_token_ttl_s: int = Field(default=120, ge=30, le=300)

    # Operational defaults
    call_ring_timeout_s: int = Field(default=45, ge=5, le=300)
    call_max_minutes: int = Field(default=60, ge=1, le=240)
    staff_offline_after_s: int = Field(default=75, ge=5, le=300)
    reconnect_grace_s: int = Field(default=30, ge=5, le=300)
    reminder_catchup_minutes: int = 15
    max_ai_streams: int = Field(default=8, ge=1, le=256)
    ai_timeout_s: float = Field(default=45.0, gt=0, le=300)
    outbox_max_attempts: int = 5
    session_ttl_hours: int = Field(default=12, ge=1, le=168)
    media_token_ttl_s: int = Field(default=120, ge=30, le=600)
    transcript_retention_days: int = Field(default=30, ge=1)

    demo_controls_enabled: bool | None = None

    # Staff-only insights and proactive appointment suggestions
    insights_enabled: bool = True
    insights_debounce_s: float = 15.0
    insights_min_interval_s: float = 20.0
    suggestions_enabled: bool = True
    suggestion_window_turns: int = 10
    suggestion_horizon_days: int = 30

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, v: str) -> str:
        return async_database_url(v)

    @field_validator("web_origin", "api_base_url")
    @classmethod
    def _https_host(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        return v if "://" in v else f"https://{v}"

    @field_validator("ws_public_url")
    @classmethod
    def _socket_host(cls, value: str) -> str:
        return value.strip().rstrip("/")

    def model_post_init(self, context, /) -> None:
        if self.app_env != "development" and self.demo_controls_enabled:
            raise RuntimeError("Demo controls are limited to development.")
        if self.app_env == "practice" and self.ai_mode != "mock":
            raise RuntimeError("Practice workspaces require AI_MODE=mock.")
        for kind, urls in (("stun", self.stun_urls), ("turn", self.turn_urls)):
            for url in urls:
                suffix = r"(?:\?transport=(?:tcp|udp))?" if kind == "turn" else ""
                match = re.fullmatch(rf"{kind}s?:(?:[\w.-]+|\[[\da-fA-F:]+\])(?::(\d{{1,5}}))?{suffix}", url, re.ASCII)
                if not match or (match[1] and not 1 <= int(match[1]) <= 65535):
                    raise RuntimeError(f"Invalid {kind.upper()} URL. Use a hostname and optional port, no credentials.")
        turn_key = self.webrtc_turn_secret.get_secret_value()
        if self.turn_urls and (len(turn_key) < 32 or any(char.isspace() for char in turn_key)):
            raise RuntimeError("Set WEBRTC_TURN_SECRET to a relay secret of at least 32 characters.")
        if self.call_media_provider == "livekit":
            try:
                endpoint = AnyWebsocketUrl(self.livekit_url)
            except ValueError:
                raise RuntimeError("LIVEKIT_URL must be a WebSocket origin.") from None
            local = self.app_env == "development" and endpoint.host in {"localhost", "127.0.0.1", "[::1]"}
            if (not local and endpoint.scheme != "wss") or endpoint.path != "/" or not endpoint.port or any(
                field is not None for field in (endpoint.username, endpoint.password, endpoint.query, endpoint.fragment)
            ):
                raise RuntimeError("LIVEKIT_URL must be a secure WebSocket origin (ws only on dev loopback).")
            self.livekit_url = str(endpoint).rstrip("/")
            secret = self.livekit_api_secret.get_secret_value()
            if (not self.livekit_api_key or len(secret) < 32
                    or any(char.isspace() for char in self.livekit_api_key + secret)):
                raise RuntimeError("Set LIVEKIT_API_KEY and a LIVEKIT_API_SECRET of at least 32 characters.")
        if not self.gemini_api_key:
            self.gemini_api_key = os.environ.get("GOOGLE_API_KEY", "")
        if "ws_public_url" not in self.model_fields_set and self.api_base_url:
            if self.api_base_url.startswith("https://"):
                self.ws_public_url = "wss://" + self.api_base_url[len("https://"):]
            elif self.api_base_url.startswith("http://"):
                self.ws_public_url = "ws://" + self.api_base_url[len("http://"):]

    def validate_runtime(self) -> None:
        """Require deployment credentials only for running services, not migration or provisioning tools."""
        try:
            ZoneInfo(self.app_timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise RuntimeError("APP_TIMEZONE must be a valid IANA time zone.") from None
        if self.audio_recording_enabled:
            raise RuntimeError("Kiro does not support audio recording. Set AUDIO_RECORDING_ENABLED=false.")
        if self.app_env == "development":
            return
        if len(self.session_secret) < 32 or len(set(self.session_secret)) < 10 or self.session_secret != self.session_secret.strip():
            raise RuntimeError("Set SESSION_SECRET to a fresh, cryptographically random secret of at least 32 characters.")
        for origin in [*self.allowed_origins, self.api_base_url]:
            self._validate_origin(origin)
        self._validate_origin(self.ws_public_url, websocket=True)
        try:
            database = make_url(self.database_url)
        except (ArgumentError, ValueError):
            raise RuntimeError("Invalid DATABASE_URL.") from None
        name = database.database or ""
        if not name or database.drivername != "postgresql+asyncpg":
            raise RuntimeError("DATABASE_URL must select a PostgreSQL database.")
        if self.app_env == "practice":
            if not re.fullmatch(r"kiro_practice(?:_[a-z0-9_]+)?", name):
                raise RuntimeError("Practice requires a separate kiro_practice or kiro_practice_<suffix> database.")
            if self.has_key("gemini") or self.has_key("openai"):
                raise RuntimeError("Do not supply AI credentials to practice services.")
            return
        if (database.password in ("kiro", "postgres", "password") or
                re.fullmatch(r"kiro_(?:demo|practice|test|e2e)(?:_.*)?", name)):
            raise RuntimeError("Production requires separate database credentials and a non-test database.")
        if not self.live_ai_configured:
            raise RuntimeError("Production requires AI_MODE=live and a key for the selected AI_PROVIDER.")

    def _validate_origin(self, value: str, websocket: bool = False) -> None:
        try:
            parsed = AnyWebsocketUrl(value) if websocket else AnyHttpUrl(value)
        except ValueError:
            raise RuntimeError("Invalid public origin. Check WEB_ORIGIN, API_BASE_URL, WS_PUBLIC_URL and EXTRA_ORIGINS.") from None
        secure = parsed.scheme in ("https", "wss")
        local = self.app_env == "practice" and parsed.host in ("localhost", "127.0.0.1", "[::1]")
        if (not (secure or local) or not parsed.port or parsed.path != "/" or "*" in value
                or any(field is not None for field in (parsed.username, parsed.password, parsed.query, parsed.fragment))
                or str(parsed).rstrip("/") != value):
            raise RuntimeError("Use exact HTTPS/WSS origins without paths or credentials; HTTP/WS only for local practice.")

    @property
    def stun_urls(self) -> list[str]:
        return [url.strip() for url in self.webrtc_stun_urls.split(",") if url.strip()]

    @property
    def turn_urls(self) -> list[str]:
        return [url.strip() for url in self.webrtc_turn_urls.split(",") if url.strip()]

    @property
    def effective_scheduling(self) -> Literal["mock", "local", "disabled"]:
        if self.app_env == "production":
            return "local" if self.scheduling_provider == "local" else "disabled"
        return "mock" if self.scheduling_provider == "mock" else "disabled"

    @property
    def demo_controls(self) -> bool:
        return self.app_env == "development" and self.demo_controls_enabled is not False

    @property
    def allowed_origins(self) -> list[str]:
        extra = [o.strip() for o in self.extra_origins.split(",") if o.strip()]
        return [self.web_origin, *extra]

    @property
    def live_ai_configured(self) -> bool:
        return self.ai_mode == "live" and self.has_key(self.ai_provider)

    def has_key(self, provider: AIProvider) -> bool:
        key = self.openai_api_key if provider == "openai" else self.gemini_api_key
        return bool(key.strip())

    def ai_model(self, job: AIJob) -> str:
        return getattr(self, f"{self.ai_provider}_{job}_model")

    def model_label(self, job: AIJob) -> str:
        return f"{self.ai_provider}:{self.ai_model(job)}"

    def voice_for(self, job: Literal["readaloud", "companion", "interpreter"], gender: str | None = None) -> str:
        voice = f"{self.ai_provider}_{job}_voice"
        if job == "interpreter":
            preference = gender if gender in ("female", "male") else self.interpreter_unknown_gender
            voice += f"_{preference}"
        return getattr(self, voice)

    def may_switch_provider(self, email: str) -> bool:
        return self.ai_mode == "live" and email.casefold() in {
            entry.strip().casefold() for entry in self.ai_provider_admin_emails.split(",") if entry.strip()
        }

    @property
    def companion_tts(self) -> str:
        if self.companion_tts_provider not in ("auto", self.ai_provider):
            return "none"
        return self.ai_provider if self.live_ai_configured else "none"

    @property
    def media_configured(self) -> bool:
        return bool(self.session_secret)


@lru_cache
def deployment_settings() -> Settings:
    return Settings()


_active_settings: ContextVar[Settings | None] = ContextVar("kiro_settings", default=None)


def get_settings() -> Settings:
    return _active_settings.get() or deployment_settings()


@contextmanager
def use_settings(settings: Settings) -> Iterator[None]:
    token = _active_settings.set(settings)
    try:
        yield
    finally:
        _active_settings.reset(token)
