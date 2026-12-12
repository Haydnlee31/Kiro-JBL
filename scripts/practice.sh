#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export KIRO_PRACTICE_ORIGIN=http://localhost:3017
export KIRO_PRACTICE_API=http://localhost:8017
export KIRO_PRACTICE_WS=ws://localhost:8017
if (( $# )); then
  if [[ $# != 2 || $1 != --host || ! ${2:-} =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ || ${#2} -gt 253 ]]; then
    echo 'Usage: ./scripts/practice.sh [--host trial.example.org]' >&2
    exit 2
  fi
  export KIRO_PRACTICE_ORIGIN="https://$2"
  export KIRO_PRACTICE_API="$KIRO_PRACTICE_ORIGIN"
  export KIRO_PRACTICE_WS="wss://$2"
  echo 'Use a separate HTTPS reverse proxy with access controls. This command does not expose the loopback ports.'
fi
docker compose version >/dev/null
docker info >/dev/null 2>&1 || { echo 'Start your Docker engine, then rerun ./scripts/practice.sh.' >&2; exit 1; }
project="kiro-practice-$(openssl rand -hex 5)"
KIRO_TEMP_SESSION_SECRET="$(openssl rand -hex 48)"
KIRO_TEMP_DB_PASSWORD="$(openssl rand -hex 24)"
export KIRO_TEMP_SESSION_SECRET KIRO_TEMP_DB_PASSWORD
compose=(docker compose --env-file /dev/null --project-name "$project" -f compose.practice.yaml)
cleanup() {
  "${compose[@]}" down --volumes --remove-orphans
}
trap cleanup EXIT
trap 'exit 130' INT TERM
"${compose[@]}" up --build --wait --wait-timeout 180
echo "Kiro practice services ready. Web origin: $KIRO_PRACTICE_ORIGIN"
echo 'Use fictional details only. Press Ctrl-C to stop and remove this temporary clinic.'
"${compose[@]}" logs --follow api worker web
