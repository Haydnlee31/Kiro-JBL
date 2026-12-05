#!/usr/bin/env bash
# Share the local Kiro stack with a teammate for free (Option A):
#   - Cloudflare quick tunnels give public HTTPS links (no account; links change every run)
#   - LiveKit Cloud (free tier) carries call audio across networks
#   - the whole site sits behind SITE_PASSWORD
# Everything runs on this Mac and stops when you press Ctrl-C. Synthetic demo data only.
#
# Needs in .env:  LIVEKIT_CLOUD_URL=wss://<project>.livekit.cloud  LIVEKIT_CLOUD_API_KEY=...  LIVEKIT_CLOUD_API_SECRET=...
# Optional in .env: SITE_PASSWORD=...  (otherwise a random one is generated each run)
set -euo pipefail
cd "$(dirname "$0")/.."
LOG=.data/share
mkdir -p "$LOG"

envval() { { grep -E "^$1=" .env 2>/dev/null || true; } | tail -1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'; }

for port in 3000 8000; do
  if lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is in use. Stop the local dev stack first (Ctrl-C in scripts/dev.sh, or close the API/web servers)."
    exit 1
  fi
done
command -v cloudflared >/dev/null || { echo "Install the tunnel tool first: brew install cloudflared"; exit 1; }

LK_URL=$(envval LIVEKIT_CLOUD_URL)
LK_KEY=$(envval LIVEKIT_CLOUD_API_KEY)
LK_SECRET=$(envval LIVEKIT_CLOUD_API_SECRET)
if [ -n "$LK_URL" ] && [ -n "$LK_KEY" ] && [ -n "$LK_SECRET" ]; then
  export LIVEKIT_PUBLIC_URL="$LK_URL" LIVEKIT_SERVER_URL="${LK_URL/wss:/https:}" \
         LIVEKIT_API_KEY="$LK_KEY" LIVEKIT_API_SECRET="$LK_SECRET"
  CALLS="LiveKit Cloud (works across networks)"
else
  CALLS="LOCAL LiveKit only: calls will NOT work for people on other networks (add LIVEKIT_CLOUD_* to .env)"
fi
export LIVEKIT_ROOM_POLLING=true  # tunnel URLs change each run, so don't depend on LiveKit webhooks

SITE_PASSWORD=$(envval SITE_PASSWORD)
[ -n "$SITE_PASSWORD" ] || SITE_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')

trap 'echo; echo "Stopping…"; kill 0' EXIT

echo "Starting database and migrations…"
docker compose up -d postgres >/dev/null
until docker compose exec -T postgres pg_isready -U kiro >/dev/null 2>&1; do sleep 1; done
uv run alembic upgrade head >/dev/null

echo "Opening tunnels…"
cloudflared tunnel --no-autoupdate --url http://localhost:3000 > "$LOG/tunnel-web.log" 2>&1 &
cloudflared tunnel --no-autoupdate --url http://localhost:8000 > "$LOG/tunnel-api.log" 2>&1 &
tunnel_url() {
  for _ in $(seq 1 60); do
    u=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$1" | head -1 || true)
    [ -n "$u" ] && { echo "$u"; return 0; }
    sleep 1
  done
  echo "Tunnel did not start; see $1" >&2
  return 1
}
WEB_URL=$(tunnel_url "$LOG/tunnel-web.log")
API_URL=$(tunnel_url "$LOG/tunnel-api.log")

export WEB_ORIGIN="$WEB_URL" EXTRA_ORIGINS="http://localhost:3000" API_BASE_URL="$API_URL"

echo "Starting API and worker…"
uv run uvicorn kiro_api.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips='*' > "$LOG/api.log" 2>&1 &
uv run python -m kiro_worker > "$LOG/worker.log" 2>&1 &

echo "Building the web app (about a minute)…"
pnpm install --silent > "$LOG/web-build.log" 2>&1
pnpm --filter @kiro/web build >> "$LOG/web-build.log" 2>&1
SITE_PASSWORD="$SITE_PASSWORD" pnpm --filter @kiro/web exec next start -p 3000 > "$LOG/web.log" 2>&1 &
until [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:3000/login)" = "401" ]; do sleep 1; done
until curl -sf http://localhost:8000/healthz >/dev/null; do sleep 1; done

family_walkthrough=""
if curl -fsS http://localhost:8000/v1/auth/demo-options | python3 -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("family_example") else 1)'; then
  family_walkthrough="    Family care     Mr Tan (patient), Mei Tan (caregiver), Nurse Ben"
fi

cat <<EOF

  Kiro is shared.  Send your teammate:
    Link:      $WEB_URL
    Password:  $SITE_PASSWORD   (any username)

  For the demo, use a separate browser profile or device for each person.
  Choose an account on the sign-in page (password kiro-demo).
    Bilingual call  Mdm Lin and Nurse Aisha
$family_walkthrough

  Calls:  $CALLS
  Logs:   $LOG/   Stop: Ctrl-C (the link stops working; a new link is made next time)

EOF
wait
