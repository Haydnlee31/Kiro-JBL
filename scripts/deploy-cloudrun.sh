#!/usr/bin/env bash
# Deploy Kiro API to Cloud Run and Kiro Web to Firebase App Hosting on project-kiro-3de6e.
# Prerequisites:
#   1. Upgrade project-kiro-3de6e to Firebase Blaze plan
#   2. Install gcloud CLI (brew install --cask google-cloud-sdk) & run: gcloud auth login
#   3. Set DATABASE_URL (Cloud SQL or Neon/Supabase Postgres), GEMINI_API_KEY, SESSION_SECRET in .env
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT_ID="${FIREBASE_PROJECT_ID:-project-kiro-3de6e}"
REGION="${CLOUD_RUN_REGION:-asia-southeast1}"

[ -f .env ] || { echo "Missing .env — copy .env.example first."; exit 1; }
set -a; . ./.env; set +a

: "${GEMINI_API_KEY:?Set GEMINI_API_KEY in .env}"
: "${SESSION_SECRET:?Set SESSION_SECRET in .env}"
: "${DATABASE_URL:?Set a cloud Postgres DATABASE_URL (Cloud SQL / Neon / Supabase) in .env}"

echo "=== 1. Deploying Firestore rules & indexes to ${PROJECT_ID} ==="
npx -y firebase-tools@latest deploy --only firestore --project "${PROJECT_ID}" --non-interactive

echo "=== 2. Deploying kiro-api (FastAPI + Gemini Assist + Worker) to Cloud Run (${REGION}) ==="
gcloud config set project "${PROJECT_ID}"
gcloud run deploy kiro-api \
  --source . \
  --region "${REGION}" \
  --allow-unauthenticated \
  --session-affinity \
  --timeout 3600 \
  --min-instances 1 \
  --max-instances 1 \
  --cpu 2 \
  --memory 2Gi \
  --set-env-vars "APP_ENV=production,AI_MODE=live,TTS_ENABLED=true,DECISIONS_API_ENABLED=true,DEMO_CONTROLS_ENABLED=true,GEMINI_ORCHESTRATOR_MODEL=gemini-4-neon,GEMINI_DRAFT_MODEL=gemini-4-neon,GEMINI_TRANSLATION_MODEL=gemini-3.5-flash-lite,GEMINI_COMPANION_MODEL=gemini-3.5-flash-lite,GEMINI_TRANSLATION_THINKING_LEVEL=minimal,GEMINI_ORCHESTRATOR_THINKING_LEVEL=low,GEMINI_DECISION_MODEL=gemini-decision-1,GEMINI_TRANSCRIPTION_MODEL=gemini-3.5-transcribe-live,GEMINI_TTS_MODEL=gemini-3.8-flash-tts,GEMINI_INTERPRETER_TTS_MODEL=gemini-3.8-flash-lite-tts,DATABASE_URL=${DATABASE_URL},SESSION_SECRET=${SESSION_SECRET},GEMINI_API_KEY=${GEMINI_API_KEY}"

API_URL=$(gcloud run services describe kiro-api --region "${REGION}" --format 'value(status.url)')
WS_URL="${API_URL/https:\/\//wss:\/\/}"
gcloud run services update kiro-api --region "${REGION}" --update-env-vars "API_BASE_URL=${API_URL},WS_PUBLIC_URL=${WS_URL}"

echo "=== 3. Cloud Run API live at: ${API_URL} ==="
echo "Next: update KIRO_API_ORIGIN in apphosting.yaml to ${API_URL}, then run:"
echo "  npx -y firebase-tools@latest deploy --only apphosting --project ${PROJECT_ID}"
