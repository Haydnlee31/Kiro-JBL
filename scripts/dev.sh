#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec uv run --frozen python scripts/local.py demo --web-port 3000 --api-port 8000 "$@"
