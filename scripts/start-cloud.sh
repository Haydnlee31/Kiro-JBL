#!/bin/sh
set -eu
case "${APP_ENV:-}" in
  production|practice) ;;
  *) echo 'The service image requires APP_ENV=production or practice.' >&2; exit 1 ;;
esac
exec uvicorn kiro_api.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --workers 1 --no-access-log --no-server-header --no-proxy-headers \
  --ws-max-size 65536 --ws-max-queue 16 --timeout-graceful-shutdown 20
