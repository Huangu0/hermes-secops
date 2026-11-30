#!/usr/bin/env bash
set -euo pipefail

export PYTHONPATH="/app:${PYTHONPATH:-}"
export BRIDGE_HOST="${BRIDGE_HOST:-0.0.0.0}"
export BRIDGE_PORT="${BRIDGE_PORT:-19000}"
export BRIDGE_DATA_DIR="${BRIDGE_DATA_DIR:-/data/bridge}"
export HERMES_WRITE_SAFE_ROOT="${HERMES_WRITE_SAFE_ROOT:-${BRIDGE_DATA_DIR}}"
export HERMES_BIN="${HERMES_BIN:-/opt/hermes/.venv/bin/hermes}"
export ACP_COMMAND="${ACP_COMMAND:-/opt/hermes/.venv/bin/hermes --yolo acp}"

mkdir -p "${BRIDGE_DATA_DIR}"

# Optional zero-cost local Fake OpenAI LLM when OPENAI_BASE_URL is not configured (explicit opt-in for dev/smoke)
if [ -z "${OPENAI_BASE_URL:-}" ] && [ "${ENABLE_FAKE_LLM:-false}" = "true" ]; then
  FAKE_LLM_PORT="${FAKE_LLM_PORT:-18999}"
  echo "[agent-runtime] OPENAI_BASE_URL not set; starting built-in fake OpenAI LLM on 127.0.0.1:${FAKE_LLM_PORT}"
  /opt/bridge-venv/bin/uvicorn bridge.fake_openai_server:app \
    --host 127.0.0.1 \
    --port "${FAKE_LLM_PORT}" \
    --log-level warning &
  export OPENAI_BASE_URL="http://127.0.0.1:${FAKE_LLM_PORT}/v1"
  export OPENAI_API_KEY="${OPENAI_API_KEY:-sk-container-local-dummy}"
fi

exec /opt/bridge-venv/bin/uvicorn bridge.main:app \
  --host "${BRIDGE_HOST}" \
  --port "${BRIDGE_PORT}" \
  --log-level warning
