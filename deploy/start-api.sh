#!/bin/sh
# Container entrypoint: prepare the schema and first administrator (idempotent), then serve the API and the React build.
set -e
python -m backend.manage bootstrap-cloud
if [ "${SOC_SEED_DEMO_HISTORY:-false}" = "true" ]; then
  python -m backend.manage seed-history
fi
# The hosting proxy terminates TLS and forwards the client address used by the audit log.
exec uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips "*"
