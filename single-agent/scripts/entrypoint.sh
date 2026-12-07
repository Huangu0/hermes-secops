#!/usr/bin/env bash
set -euo pipefail

export PYTHONPATH="/app:${PYTHONPATH:-}"
export HERMES_HOME="${HERMES_HOME:-/data/hermes}"
export SINGLE_AGENT_DATA_DIR="${SINGLE_AGENT_DATA_DIR:-/data/single-agent}"
export ACTIVE_PROFILE="${ACTIVE_PROFILE:-default}"
export HERMES_BIN="${HERMES_BIN:-/opt/hermes/.venv/bin/hermes}"
export ACP_COMMAND="${ACP_COMMAND:-/opt/hermes/.venv/bin/hermes --yolo acp}"

mkdir -p "${HERMES_HOME}" "${HERMES_HOME}/profiles" "${SINGLE_AGENT_DATA_DIR}"

DASHBOARD_PID=""
cleanup() {
  if [ -n "${DASHBOARD_PID}" ] && kill -0 "${DASHBOARD_PID}" 2>/dev/null; then
    kill "${DASHBOARD_PID}" 2>/dev/null || true
    wait "${DASHBOARD_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

# Launch native Hermes Dashboard WebUI on isolated management port when enabled
if [ "${HERMES_DASHBOARD_ENABLED:-true}" = "true" ] && [ -x "${HERMES_BIN}" ]; then
  DASH_HOST="${HERMES_DASHBOARD_HOST:-0.0.0.0}"
  DASH_PORT="${HERMES_DASHBOARD_PORT:-9119}"
  echo "[single-agent] Starting native Hermes Dashboard WebUI on ${DASH_HOST}:${DASH_PORT}"
  "${HERMES_BIN}" serve --host "${DASH_HOST}" --port "${DASH_PORT}" >/proc/1/fd/1 2>/proc/1/fd/2 &
  DASHBOARD_PID="$!"
fi

exec /opt/single-agent-venv/bin/uvicorn app.main:create_app --factory \
  --host "${SINGLE_AGENT_HOST:-0.0.0.0}" \
  --port "${SINGLE_AGENT_PORT:-19200}" \
  --log-level warning
