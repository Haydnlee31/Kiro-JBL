<div align="center">

<img src="apps/web/app/icon.svg" alt="Kiro logo" width="72">

# Kiro (Gemini + Pure Firebase Edition)

![Python 3.13](https://img.shields.io/badge/python-3.13-blue?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![Gemini 4 Neon](https://img.shields.io/badge/Gemini-4%20Neon%20%2B%20Decisions%20%2B%20Live%20%2B%20TTS-4285F4?logo=google&logoColor=white)
![Firebase](https://img.shields.io/badge/Firebase-App%20Hosting%20%2B%20Firestore%20%2B%20Cloud%20Run-FFCA28?logo=firebase&logoColor=black)

**Call your nurse. In your own language.**

Older patients call their human nurse directly as a normal voice call between two people. Kiro quietly assists the
conversation with live captions, English ↔ Mandarin ↔ Malay translation, a verbatim gender-matched Gemini 3.8
interpreter voice, one-tap appointment follow-ups, rolling nurse insights, and a warm AI companion between visits —
built on **Gemini 4 Neon**, **Gemini Decisions API**, **Gemini Live Transcribe**, **Gemini 3.8 TTS**, and **Pure Firebase**.

</div>

## Architecture

```mermaid
flowchart LR
  P["Patient app<br/>(Next.js 16 on Firebase App Hosting)"] <-->|"P2P voice (WebRTC via Firestore signaling)"| N["Nurse app<br/>(Next.js 16 on Firebase App Hosting)"]
  P & N -->|"REST + Events WS + Voice Assist WS"| API["Kiro API & Assist Hub<br/>FastAPI on Cloud Run"]
  API --- DB[("PostgreSQL / Cloud SQL")]
  API --- FS[("Cloud Firestore<br/>WebRTC Signaling")]
  API -->|"Orchestrator · Translation · Insights · Companion"| G4["Gemini 4 Neon<br/>(gemini-4-neon)"]
  API -->|"Zero-token Intent Gate & Risk Triage"| GD["Gemini Decisions API<br/>(gemini-decision-1)"]
  API -->|"Per-speaker Streaming ASR"| GL["Gemini Live API<br/>(gemini-3.5-transcribe-live)"]
  API -->|"Interpreter & Companion Voices (24 kHz PCM16)"| GT["Gemini 3.8 TTS<br/>(gemini-3.8-flash-lite-tts · gemini-3.8-flash-tts)"]
```

## AI Model Stack

Every model is configurable via `.env`:

| Job | Model | Gemini API Surface | Setting |
|---|---|---|---|
| Caption & chat translation (streamed + glossary + deterministic checks) | `gemini-4-neon` | Interactions API (`v1`) | `GEMINI_TRANSLATION_MODEL` |
| Rolling call insights, summaries, staff drafts, slot extraction | `gemini-4-neon` | Interactions API (`v1`) | `GEMINI_ORCHESTRATOR_MODEL` |
| Fast appointment-intent gate & clinical urgency rubric triage | `gemini-decision-1` | Decisions API (`v1beta`, 0 output tokens) | `GEMINI_DECISION_MODEL` |
| Kiro Companion replies & daily check-in extraction | `gemini-4-neon` | Interactions API (`v1`) | `GEMINI_COMPANION_MODEL` |
| Live per-speaker call & companion speech recognition | `gemini-3.5-transcribe-live` | Gemini Live API (WebSocket) | `GEMINI_TRANSCRIPTION_MODEL` |
| Verbatim gender-matched call interpreter ("Hear Kiro") | `gemini-3.8-flash-lite-tts` | Interactions Audio Stream (`audio/l16`, 24 kHz) | `GEMINI_INTERPRETER_TTS_MODEL` |
| Kiro Companion voice & approved message read-aloud | `gemini-3.8-flash-tts` | Interactions Audio (`audio/l16` / `audio/wav`) | `GEMINI_TTS_MODEL` |

## Safety & Scope

- **Human-first calling:** Patient and nurse talk directly over WebRTC P2P; AI never answers or replaces the nurse.
- **Relay, never author:** The interpreter voice (`gemini-3.8-flash-lite-tts`) speaks only the final, cross-checked translation verbatim in the speaker's gender (`Aoede` female / `Charon` male).
- **Propose, never act:** Staff-only suggestions, drafts, and rolling insights; nothing reaches the patient without a staff tap.
- **Supported languages:** English (`en`), Mandarin (`zh`), and Malay (`ms`).

## Local Development

Prerequisites: Docker (Postgres), [uv](https://docs.astral.sh/uv/), Node 20+ with pnpm.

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
uv run python scripts/smoke_gemini.py          # Live Gemini 4 Neon + Decisions + TTS check
```

## Deploying to Firebase

1. Deploy Firestore security rules & indexes (`firestore.rules`, `firestore.indexes.json`):
   ```bash
   npx -y firebase-tools@latest deploy --only firestore
   ```
2. Build and deploy the FastAPI + WebSocket Assist service to Cloud Run (`Dockerfile.api`, `cloudrun.yaml`):
   ```bash
   gcloud run deploy kiro-api --source . --region asia-southeast1 --session-affinity --timeout 3600
   ```
3. Configure secrets (`NEXT_PUBLIC_FIREBASE_*`, `SITE_PASSWORD`) and deploy the Next.js 16 frontend via **Firebase App Hosting** (`firebase.json`, `apphosting.yaml`):
   ```bash
   npx -y firebase-tools@latest deploy --only apphosting
   ```

## Demo Accounts

Password for every account: `kiro-demo` (one-click buttons on `/login`).
- `nurse.aisha@demo.kiro` (Nurse, female)
- `patient.lim@demo.kiro` (Patient, Mandarin, male)
- `patient.lin@demo.kiro` (Patient, Mandarin, female)
- `patient.siti@demo.kiro` (Patient, Malay, female)
- `patient.tan@demo.kiro` (Patient, English, male)
- `caregiver.mei@demo.kiro` (Caregiver)
- `nurse.ben@demo.kiro` (Nurse, male)
- `doctor.chen@demo.kiro` (Doctor)
