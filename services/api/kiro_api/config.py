from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    app_env: str = "development"
    app_timezone: str = "Asia/Singapore"
    app_name: str = "Kiro"
    database_url: str = "postgresql+asyncpg://kiro:kiro@localhost:5433/kiro"
    session_secret: str = "dev-insecure-change-me"
    web_origin: str = "http://localhost:3000"
    extra_origins: str = ""  # comma separated, e.g. https://192.168.1.5:3443 for LAN testing
    api_base_url: str = "http://localhost:8000"
    # Public WebSocket base URL for browser voice assist and fallback WebRTC signaling (e.g. wss://<cloud-run-host>)
    ws_public_url: str = "ws://localhost:8000"

    # ---- Gemini AI Stack ------------------------------------------------------------------------
    ai_mode: Literal["mock", "live"] = "mock"
    gemini_api_key: str = ""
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
    gemini_transcription_model: str = "gemini-3.5-transcribe-live"

    # Gemini 3.8 TTS (streaming 24 kHz PCM16 for live voices, WAV for approved message read-aloud)
    tts_enabled: bool = False
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_interpreter_tts_model: str = "gemini-3.8-flash-lite-tts"
    gemini_companion_voice: str = "Kore"
    gemini_interpreter_voice_female: str = "Aoede"
    gemini_interpreter_voice_male: str = "Charon"
    gemini_readaloud_voice: str = "Kore"

    # Private, link-specific caregiver voices. Never used on clinical calls or by standard Kiro.
    inworld_api_key: str = ""
    inworld_tts_model: str = "inworld-tts-2"

    # Kiro Companion (AI companion, separate from the human nurse line)
    companion_enabled: bool = True
    companion_tts_provider: Literal["auto", "gemini", "none"] = "auto"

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
    interpreter_tts_provider: Literal["auto", "gemini", "none"] = "auto"
    interpreter_unknown_gender: Literal["female", "male"] = "female"
    interpreter_max_lag_s: float = 20.0

    scheduling_provider: Literal["mock"] = "mock"
    delivery_provider: Literal["in_app"] = "in_app"
    audio_recording_enabled: bool = False

    # Operational defaults
    call_ring_timeout_s: int = 45
    call_max_minutes: int = 60
    staff_offline_after_s: int = 75
    reconnect_grace_s: int = 30
    reminder_catchup_minutes: int = 15
    max_ai_streams: int = 8
    ai_timeout_s: float = 45.0
    outbox_max_attempts: int = 5
    session_ttl_hours: int = 12
    media_token_ttl_s: int = 600
    transcript_retention_days: int = 30
    tts_cache_dir: str = str(ROOT / ".data" / "tts")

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
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+asyncpg://" + v[len(prefix):]
        return v

    @field_validator("web_origin", "api_base_url")
    @classmethod
    def _https_host(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        return v if "://" in v else f"https://{v}"

    def model_post_init(self, __context) -> None:
        if not self.gemini_api_key:
            self.gemini_api_key = os.environ.get("GOOGLE_API_KEY", "")
        if "WS_PUBLIC_URL" not in os.environ and self.api_base_url:
            if self.api_base_url.startswith("https://"):
                self.ws_public_url = "wss://" + self.api_base_url[len("https://"):]
            elif self.api_base_url.startswith("http://"):
                self.ws_public_url = "ws://" + self.api_base_url[len("http://"):]

    @property
    def demo_controls(self) -> bool:
        return self.app_env == "development" if self.demo_controls_enabled is None else self.demo_controls_enabled

    @property
    def allowed_origins(self) -> list[str]:
        extra = [o.strip() for o in self.extra_origins.split(",") if o.strip()]
        return [self.web_origin, *extra]

    @property
    def live_ai_configured(self) -> bool:
        return self.ai_mode == "live" and bool(self.gemini_api_key)

    @property
    def companion_tts(self) -> str:
        """Resolved companion voice provider: 'gemini' | 'none'."""
        if self.companion_tts_provider == "none":
            return "none"
        return "gemini" if self.live_ai_configured else "none"

    @property
    def media_configured(self) -> bool:
        """Firebase WebRTC + WebSocket assist is always available with the server session secret."""
        return bool(self.session_secret)

    def interpreter_gemini_voice(self, gender: str | None) -> str:
        g = gender if gender in ("female", "male") else self.interpreter_unknown_gender
        return self.gemini_interpreter_voice_female if g == "female" else self.gemini_interpreter_voice_male


@lru_cache
def get_settings() -> Settings:
    return Settings()
