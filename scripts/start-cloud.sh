#!/usr/bin/env bash
# Cloud entrypoint: migrate, seed synthetic demo data once, then run the API and the worker together.
# If either process exits, the container exits so the platform restarts it.
set -euo pipefail
cd "$(dirname "$0")/.."
alembic upgrade head
python -m kiro_api.seed --if-empty
uvicorn kiro_api.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*' &
python -m kiro_worker &
wait -n
exit 1
