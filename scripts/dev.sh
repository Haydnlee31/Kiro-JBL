#!/usr/bin/env bash
# Start the whole local stack: infra, migrations, API, worker, web. Logs in .data/*.log. Ctrl-C stops app processes.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "Create .env from .env.example first"; exit 1; }
set -a; . ./.env; set +a
mkdir -p .data
docker compose up -d
until docker compose exec -T postgres pg_isready -U kiro >/dev/null 2>&1; do sleep 1; done
uv sync -q
uv run alembic upgrade head
if [ "${1:-}" = "--reset" ]; then uv run python -m kiro_api.seed --reset; fi
pnpm install --silent
trap 'kill 0' EXIT
uv run uvicorn kiro_api.main:app --host 0.0.0.0 --port 8000 > .data/api.log 2>&1 &
uv run python -m kiro_worker > .data/worker.log 2>&1 &
pnpm dev:web 2>&1 | tee .data/web.log
