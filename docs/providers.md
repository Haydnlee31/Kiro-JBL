# Gemini and OpenAI in Kiro

**Use synthetic data only.** Never put real patient information, transcripts or recordings in a
demo, fixture, prompt or report. Live checks send synthetic text to an external provider and can
incur charges. Keep API keys in server-side secrets, never in browser code, command arguments or logs.

## Choose a provider

- `AI_MODE=mock` (default) uses local examples. It does not contact an AI provider, generate
  speech or apply clinic overrides. `APP_ENV=practice` requires this mode. Visitors can speak
  to each other but captions and voice Companion are unavailable. Only the supplied sample
  phrases have preset translations. Simulated microphone transcripts are for browser tests only.
- `AI_MODE=live` selects one provider for text and speech. Set `AI_PROVIDER=gemini` (default) with
  `GEMINI_API_KEY` (or `GOOGLE_API_KEY`), or `AI_PROVIDER=openai` with `OPENAI_API_KEY`. A missing
  key makes that provider unavailable; Kiro does not send the request to the other provider.
  Provide both keys only if both providers are approved for use.

Set the same configuration on the API and worker and restart them after environment changes.
`AI_PROVIDER` is the server default, not a way to replace a saved clinic override. Call media
transport (`CALL_MEDIA_PROVIDER`) is a [separate choice](livekit.md).

### Let authorized staff switch a clinic

In live mode, set `AI_PROVIDER_ADMIN_EMAILS` to a comma-separated list of approved nurse or doctor
account emails. Matching is case-insensitive. The list is empty by default. After signing in, open
**Account and settings → Clinic AI provider**, choose **Google Gemini**, **OpenAI** or **Server default**,
then **Apply to clinic**. This changes processing for everyone in the clinic, not just the signed-in user.
New requests use the selection immediately. Existing voice connections must reconnect to switch.

The same controls are available to authorized staff through the authenticated API:

- `GET /v1/settings/ai-provider` returns `active`, `default`, `configured` and `overridden`. Configured
  means a server key is present, not that the model or account has been tested.
- `PATCH /v1/settings/ai-provider` accepts `{"provider":"openai"}`, `{"provider":"gemini"}` or
  `{"provider":"default"}`. Send the session cookie, `Content-Type: application/json` and the session's
  `X-Kiro-CSRF` token. A successful change is audited. `default` clears the clinic override.
  Selecting a provider without a key, including an unconfigured default, returns `409`.

## Model and voice defaults

These are Kiro's configuration defaults, not a guarantee of provider access. Prefix each setting
suffix with `GEMINI_` or `OPENAI_`, for example `OPENAI_TRANSLATION_MODEL`.

| Job | Setting suffix | Gemini | OpenAI |
| --- | --- | --- | --- |
| Insights and appointment extraction | `ORCHESTRATOR_MODEL` | `gemini-4-neon` | `gpt-5.4-mini` |
| Reply drafts and summaries | `DRAFT_MODEL` | `gemini-4-neon` | `gpt-5.4-mini` |
| Chat and caption translation | `TRANSLATION_MODEL` | `gemini-3.5-flash-lite` | `gpt-5.4-mini` |
| Companion replies | `COMPANION_MODEL` | `gemini-3.5-flash-lite` | `gpt-5.4-mini` |
| Appointment and risk signals | `DECISION_MODEL` | `gemini-decision-1` | `gpt-5.4-mini` |
| Speech recognition | `TRANSCRIPTION_MODEL` | `gemini-transcribe-live-1` | `gpt-live-transcribe` |
| Companion and read-aloud | `TTS_MODEL` | `gemini-3.8-flash-tts` | `gpt-realtime-2.1-mini` |
| Interpreter | `INTERPRETER_TTS_MODEL` | `gemini-3.8-flash-lite-tts` | `gpt-realtime-2.1-mini` |

Kiro supports English (`en`), Mandarin (`zh`) and Malay (`ms`). Gemini uses Interactions, Decisions
and Live transcription. OpenAI uses structured Responses and Realtime audio. For `gpt-live-transcribe`,
Kiro connects with `?intent=transcription`, sends 24 kHz PCM16 and manually commits each utterance;
it does not send `turn_detection`. `DECISIONS_API_ENABLED=false` disables the optional intent and
risk signals for either provider. They do not authorize actions or replace staff review.

Only stock synthetic voices are supported. Companion and read-aloud default to `Kore` (Gemini) or
`marin` (OpenAI). The female/male interpreter presets are `Aoede`/`Charon` or `coral`/`cedar`.
The preset is a preference, not the speaker's own voice. No voice samples or enrollment are needed.

- `COMPANION_TTS_PROVIDER` and `INTERPRETER_TTS_PROVIDER` default to `auto` (follow the active
  provider). `none` disables that voice. An explicit `gemini` or `openai` only enables it when that
  provider is active. `INTERPRETER_ENABLED=false` also disables interpreter speech.
- `TTS_ENABLED` controls approved-message read-aloud separately and defaults to `false`.
- OpenAI speech is buffered until the output transcript matches the requested script after normalization.
  An incomplete or changed reading is rejected. This check does not establish pronunciation accuracy.
- Treat live captions as fallible. Kiro retires a Gemini transcription connection at an idle
  boundary after nine minutes, 105 seconds of silence or a provider `GoAway` notice. The next
  utterance opens a new connection without replaying audio. Continuous speech or pending turns
  may prevent renewal before the ten-minute provider limit. Check caption status, rejoin if
  necessary and verify important details in writing. Test duration, accent and interruption
  handling with synthetic examples before enabling it for users.

## Run synthetic checks

From the repository root with the Python environment installed, run these offline first:

```sh
.venv/bin/python scripts/smoke_ai.py --provider gemini
.venv/bin/python scripts/smoke_ai.py --provider openai
.venv/bin/python scripts/eval_translation.py
.venv/bin/python scripts/make_voice_fixtures.py --pause 1.2
```

The scripts use process settings only, not a dotenv file, database or saved clinic selection.
Even with `AI_MODE=live`, they run offline unless **both** `--live` and an explicit `--provider`
are supplied. For live checks, inject the selected key securely into the process environment and
choose only the commands and provider you intend to test:

```sh
.venv/bin/python scripts/smoke_ai.py --live --provider gemini
.venv/bin/python scripts/smoke_ai.py --live --provider openai
.venv/bin/python scripts/eval_translation.py --live --provider openai gpt-5.4-mini
.venv/bin/python scripts/make_voice_fixtures.py --live --provider gemini --pause 1.2
```

- **Smoke:** checks model names, mock translation and local notes offline. Live mode exercises
  translation, enabled decisions, staff insights and enabled interpreter/Companion voices. It checks
  transcription configuration only; it does not open an ASR connection or test a call.
- **Translation:** checks built-in synthetic references offline. Live mode uses the selected translation
  model unless you pass one or more model IDs. It replaces `.data/translation_eval.json` with latency,
  term matches and review flags. Missing responses fail the run. These heuristics cannot certify
  accuracy; have a bilingual reviewer inspect the translations.
- **Voice fixture:** checks timing in memory offline. Live mode synthesizes two fixed Mandarin phrases
  with the selected Companion voice and replaces `fixtures/audio/zh_pause_mid_sentence.wav` with
  24 kHz mono PCM16 audio. The inserted pause is 0–60 seconds (default 1.2). No audio is uploaded.
