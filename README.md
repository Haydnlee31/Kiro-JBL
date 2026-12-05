<div align="center">

<img src="apps/web/app/icon.svg" alt="Kiro logo" width="72">

# Kiro

![Python 3.13](https://img.shields.io/badge/python-3.13-blue?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![Gemini API](https://img.shields.io/badge/Gemini-4%20Neon%20%2B%203.5%20Flash--Lite%20%2B%20Decisions%20%2B%20Live%20%2B%203.8%20TTS-4285F4?logo=google&logoColor=white)
![Google Cloud Run](https://img.shields.io/badge/Google%20Cloud%20Run-4285F4?logo=googlecloud&logoColor=white)

**Call your nurse. In your own language.**

Older patients call their human nurse directly as a normal voice call between two people. Kiro quietly assists the
conversation with real-time live captions, English ↔ Mandarin ↔ Malay translation, a verbatim Gemini 3.8 interpreter
voice (with optional **Clone My Voice** replication), one-tap appointment follow-ups, rolling nurse insights, and a warm
voice companion between visits.

**[Live Demo](https://kiro-web-439556970557.asia-southeast1.run.app)** · **[Demo Video](https://www.youtube.com/watch?v=Kqrdka5x8FI)** · **[Judge Walkthrough (DEMO.md)](./DEMO.md)**

</div>

## Demo Video

<div align="center">

[![Watch the Kiro Demo Video](https://img.youtube.com/vi/Kqrdka5x8FI/maxresdefault.jpg)](https://www.youtube.com/watch?v=Kqrdka5x8FI)

*[Watch on YouTube](https://www.youtube.com/watch?v=Kqrdka5x8FI)*

</div>

## Key Capabilities

- **Direct P2P Nurse Calling:** Human-to-human WebRTC voice call with mutual-consent live captions and real-time English ↔ Mandarin ↔ Malay translation.
- **Private Verbatim Interpreter ("Hear Kiro"):** Streams translated speech privately to opted-in listeners via `gemini-3.8-flash-lite-tts` while gently ducking the original voice.
- **Clone My Voice (Gemini Voice Replication):** Patients and clinicians can record a short voice sample directly from the home screen or top bar (`client.voices.create`) so Kiro speaks their translations in their own voice.
- **One-Tap "Done speaking" (`commit_turn`):** Manual turn-commit button during calls and Companion sessions for noisy environments where ambient sound delays automatic end-of-speech detection.
- **Clinical Copilot for Staff:** Rolling call insights, post-call summaries, appointment suggestions, and bilingual draft replies — always staff-only until explicitly approved.
- **Kiro Companion:** Warm solo voice check-ins between clinic visits with deterministic clinical safety guards.

## Architecture

```mermaid
flowchart LR
  P["Patient App<br/>(Next.js 16 · Cloud Run)"] <-->|"P2P Human Voice (WebRTC)"| N["Nurse / Doctor App<br/>(Next.js 16 · Cloud Run)"]
  P & N -->|"REST + Events WS + RTC Signaling WS + Assist WS"| API["Kiro API & Assist Hub<br/>(FastAPI · Cloud Run)"]
  API --- DB[("PostgreSQL<br/>(Supabase Pooler :6543 / :5432)")]
  API -->|"Insights · Summaries · Drafts · Slots"| G4["Gemini 4 Neon<br/>(gemini-4-neon)"]
  API -->|"Low-Latency Translation & Companion"| G35["Gemini 3.5 Flash-Lite<br/>(gemini-3.5-flash-lite)"]
  API -->|"Zero-Token Intent Gate & Urgency Triage"| GD["Gemini Decisions API<br/>(gemini-decision-1)"]
  API -->|"Per-Speaker Streaming ASR"| GL["Gemini Live API<br/>(gemini-3.5-transcribe-live)"]
  API -->|"Interpreter, Companion & Voice Replication (24 kHz PCM16)"| GT["Gemini 3.8 TTS<br/>(gemini-3.8-flash-lite-tts · gemini-3.8-flash-tts)"]
```

- **Human Audio:** Runs peer-to-peer over WebRTC (`RTCPeerConnection`), signaled over HMAC-authenticated WebSockets (`/v1/ws/rtc/{room}`) with deterministic offer initiation, serialized signaling, and ICE candidate buffering.
- **Live Captions & Interpreter Audio:** Per-speaker 16 kHz PCM16 audio streams over `/v1/ws/call-assist/{call_id}` through energy VAD → `gemini-3.5-transcribe-live` → `gemini-3.5-flash-lite` translation → `gemini-3.8-flash-lite-tts` (or `gemini-3.8-flash-tts` when using a replicated voice), streaming 24 kHz PCM16 back only to opted-in listeners.
- **Kiro Companion Voice:** Streams over `/v1/ws/companion-voice/{session_id}` using `gemini-3.5-transcribe-live` → `gemini-3.5-flash-lite` (with deterministic pre/post safety guards) → `gemini-3.8-flash-tts`.

## AI Model Stack

Every model is configurable via `.env`:

| Job | Model | Gemini API Surface | Setting |
|---|---|---|---|
| Real-time caption & chat translation (streamed + glossary + checks) | `gemini-3.5-flash-lite` | Interactions API (`v1`, `thinking_level=minimal`) | `GEMINI_TRANSLATION_MODEL` |
| Kiro Companion replies & daily check-in extraction | `gemini-3.5-flash-lite` | Interactions API (`v1`, `thinking_level=minimal`) | `GEMINI_COMPANION_MODEL` |
| Rolling call insights, summaries, staff drafts, slot extraction | `gemini-4-neon` | Interactions API (`v1`, `thinking_level=low`) | `GEMINI_ORCHESTRATOR_MODEL` |
| Fast appointment-intent gate & clinical urgency rubric triage | `gemini-decision-1` | Decisions API (`v1beta`, 0 output tokens) | `GEMINI_DECISION_MODEL` |
| Live per-speaker call & companion speech recognition | `gemini-3.5-transcribe-live` | Gemini Live API (`v1beta` WebSocket) | `GEMINI_TRANSCRIPTION_MODEL` |
| Verbatim gender-matched call interpreter ("Hear Kiro") | `gemini-3.8-flash-lite-tts` | Interactions Audio Stream (`audio/l16`, 24 kHz) | `GEMINI_INTERPRETER_TTS_MODEL` |
| Companion voice, message read-aloud & Voice Replication | `gemini-3.8-flash-tts` | Interactions Audio + `client.voices.create` (`v1beta`) | `GEMINI_TTS_MODEL` |

## Safety & Scope

- **Human-first calling:** Patient and nurse talk directly over WebRTC P2P; AI never answers or replaces the nurse.
- **Relay, never author:** The interpreter speaks only the final, cross-checked translation verbatim — in the speaker's own replicated voice if cloned, or a gender-matched default voice (`Aoede` female / `Charon` male).
- **Propose, never act:** Staff-only insights, drafts, and appointment suggestions; nothing reaches the patient without a clinician's tap.
- **Supported languages:** English (`en`), Mandarin (`zh`), and Malay (`ms`).

## Demo Accounts

Password for every account: `kiro-demo` (one-click sign-in buttons on `/login`). See **[DEMO.md](./DEMO.md)** for the full judge walkthrough.

| Role | Name | Email | Language |
|---|---|---|---|
| Patient | Mdm Lim | `patient.lin@demo.kiro` | Mandarin (`zh`) |
| Patient | Mr Tan | `patient.tan@demo.kiro` | English (`en`) |
| Patient | Puan Siti | `patient.siti@demo.kiro` | Malay (`ms`) |
| Nurse | Nurse Aisha | `nurse.aisha@demo.kiro` | English (`en`) |
| Doctor | Dr Chen | `doctor.chen@demo.kiro` | English (`en`) |

## Local Development

Prerequisites: Docker (PostgreSQL), [uv](https://docs.astral.sh/uv/), Node 20+ with pnpm.

```bash
cp .env.example .env          # set SESSION_SECRET; for live Gemini set AI_MODE=live + GEMINI_API_KEY
docker compose up -d          # Postgres on :5433
uv sync
uv run alembic upgrade head
uv run python -m kiro_api.seed --reset
uv run uvicorn kiro_api.main:app --port 8000
uv run python -m kiro_worker  # reminders, outbox, companion nudges
pnpm install && pnpm dev:web  # Next.js on :3000
```

## Verification & Tests

```bash
uv run pytest                                  # Backend integration suite (real Postgres)
pnpm --filter @kiro/web typecheck              # TypeScript strict check
pnpm --filter @kiro/web build                  # Production Next.js build
uv run python scripts/smoke_gemini.py          # Live Gemini API + Decisions + TTS check
```

## Deploying to Google Cloud Run

Both services deploy cleanly to Cloud Run (`Dockerfile.api`, `Dockerfile.web`, `scripts/deploy-cloudrun.sh`):

1. Deploy `kiro-api` with `--min-instances=1 --max-instances=1 --session-affinity --timeout=3600` so both callers share the in-memory WebRTC signaling and assist hub.
2. Build and deploy `kiro-web` with `--build-arg KIRO_API_ORIGIN=<kiro-api-url>` so Next.js proxies `/api/*` requests directly to `kiro-api`.
