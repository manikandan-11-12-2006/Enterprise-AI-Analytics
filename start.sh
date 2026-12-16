#!/usr/bin/env bash
set -euo pipefail

mkdir -p /app/cube_core/data /app/data/sessions

DUCKDB_PATH="/app/cube_core/data/automotive_synthetic.duckdb"
if [ ! -f "$DUCKDB_PATH" ]; then
  echo "[start.sh] DuckDB file not found; seeding $DUCKDB_PATH ..."
  node /app/cube_core/scripts/seed_duckdb.js
fi

# Keep Cube and FastAPI JWT secrets aligned regardless of which env var was set
SHARED_CUBE_SECRET="${CUBEJS_API_SECRET:-${CUBE_API_SECRET:-eaa-render-default-secret}}"
export CUBEJS_API_SECRET="$SHARED_CUBE_SECRET"
export CUBE_API_SECRET="$SHARED_CUBE_SECRET"

export CUBEJS_DEV_MODE="false"
export CUBEJS_CACHE_AND_QUEUE_DRIVER="${CUBEJS_CACHE_AND_QUEUE_DRIVER:-memory}"
export CUBEJS_DB_TYPE="duckdb"
export CUBEJS_DB_DUCKDB_DATABASE_PATH="$DUCKDB_PATH"

export CUBE_EXECUTION_MODE="${CUBE_EXECUTION_MODE:-live}"
export CUBE_API_URL="${CUBE_API_URL:-http://127.0.0.1:4000}"
export DEFAULT_USER_ROLE="${DEFAULT_USER_ROLE:-administrator}"

echo "[start.sh] Starting Cube Core on 127.0.0.1:4000..."
(
  cd /app/cube_core
  HOST="127.0.0.1" PORT="4000" npm start
) &
CUBE_PID=$!

cleanup() {
  echo "[start.sh] Shutting down Cube Core (PID $CUBE_PID)..."
  kill "$CUBE_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Give Cube Core a brief head start without blocking Render's port-scan timeout
sleep 2

echo "[start.sh] Starting EAA FastAPI Backend on 0.0.0.0:${PORT:-8000}..."
exec python -m uvicorn backend.api.app:app --host 0.0.0.0 --port "${PORT:-8000}"
