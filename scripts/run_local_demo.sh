#!/usr/bin/env bash
# Run the whole HealthFlow stack on this machine WITHOUT Docker, for demos.
#
#   scripts/run_local_demo.sh            # or: make demo-local
#
#   Control Center   http://localhost:5173   (sign in as a synthetic persona)
#   Backend API      http://localhost:8000/docs
#   Mock systems     http://localhost:8100/docs
#
# SQLite in .demo/ (wiped on every start), FakeLLM, no API keys, synthetic data only.
# Same demo timeouts as docker-compose (inspection 15 s, housekeeping SLA 10 min).
# Ctrl-C stops everything.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin"
DATA="$ROOT/.demo"
BACKEND_PORT="${BACKEND_PORT:-8000}"
MOCK_PORT="${MOCK_PORT:-8100}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"

[ -x "$PY/python" ] || { echo "run 'make venv' first"; exit 1; }
[ -d "$ROOT/frontend/node_modules" ] || { echo "run 'make frontend-install' first"; exit 1; }
for port in "$BACKEND_PORT" "$MOCK_PORT" "$FRONTEND_PORT"; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "port $port is in use (stop that process, or set BACKEND_PORT / MOCK_PORT / FRONTEND_PORT)"; exit 1
  fi
done

rm -rf "$DATA" && mkdir -p "$DATA"
export CAREFLOW_DATABASE_URL="sqlite+pysqlite:///$DATA/careflow.db"
export CAREFLOW_CHECKPOINT_BACKEND=sqlite
export CAREFLOW_CHECKPOINT_SQLITE_PATH="$DATA/checkpoints.db"
export CAREFLOW_MOCK_BASE_URL="http://localhost:$MOCK_PORT"
export CAREFLOW_DEMO_MODE=true
export CAREFLOW_DEV_AUTH_SECRET=local-demo-only
export CAREFLOW_INSPECTION_TIMEOUT_SECONDS=15
export CAREFLOW_WORK_ORDER_SLA_SECONDS=600
export CAREFLOW_WORKER_POLL_SECONDS=0.5
export MOCK_BACKEND_INGEST_URL="http://localhost:$BACKEND_PORT/events"
export CAREFLOW_BACKEND_URL="http://localhost:$BACKEND_PORT"
export MOCK_SELF_URL="http://localhost:$MOCK_PORT"

echo "migrating $DATA/careflow.db"
(cd "$ROOT/backend" && "$PY/alembic" upgrade head >/dev/null)

trap 'echo; echo "stopping..."; kill 0' INT TERM EXIT
cd "$ROOT"
"$PY/uvicorn" mock_systems.main:app --port "$MOCK_PORT" --log-level warning > "$DATA/mock.log" 2>&1 &
(cd backend && "$PY/uvicorn" app.main:app --port "$BACKEND_PORT" --log-level warning > "$DATA/backend.log" 2>&1) &
(cd backend && "$PY/python" -m app.worker > "$DATA/worker.log" 2>&1) &
(cd frontend && npx vite --port "$FRONTEND_PORT" --strictPort > "$DATA/frontend.log" 2>&1) &

for i in $(seq 1 60); do
  if curl -fsS "http://localhost:$BACKEND_PORT/health/ready" >/dev/null 2>&1 \
     && curl -fsS "http://localhost:$MOCK_PORT/health" >/dev/null 2>&1 \
     && curl -fsS "http://localhost:$FRONTEND_PORT/" >/dev/null 2>&1; then
    cat <<EOF

HealthFlow is running (logs in .demo/*.log). Synthetic data only.
  Control Center  http://localhost:$FRONTEND_PORT
  Backend API     http://localhost:$BACKEND_PORT/docs
  Mock systems    http://localhost:$MOCK_PORT/docs

Walkthrough: DEMO.md.  Live gate in another terminal: make demo-gate-live
Ctrl-C to stop.
EOF
    wait
    exit 0
  fi
  sleep 1
done
echo "services did not become ready in 60 s; see .demo/*.log"
exit 1
