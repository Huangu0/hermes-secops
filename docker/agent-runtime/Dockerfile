# syntax=docker/dockerfile:1.7
# Container: agent-runtime (Standalone Agent-Bridge + Real Trimmed hermes-agent ACP)
# Multi-arch compatible: linux/amd64 & linux/arm64

FROM python:3.14-slim

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      git \
      curl \
      ca-certificates \
      tini && \
    rm -rf /var/lib/apt/lists/* && \
    git config --global user.name "Hermes SecOps Bridge" && \
    git config --global user.email "secops-bridge@local"

# 1. Install Agent-Bridge FastAPI runtime into /opt/bridge-venv
COPY backend/requirements.txt ./requirements.txt
RUN python3 -m venv /opt/bridge-venv && \
    /opt/bridge-venv/bin/pip install --no-cache-dir -r requirements.txt

# 2. Fetch, trim, and install pinned real hermes-agent[acp] (Python 3.14 via uv; auto-matches amd64/arm64)
ARG HERMES_GIT_REF=v0.23.1
COPY scripts/fetch_slim_hermes.sh /tmp/fetch_slim_hermes.sh
RUN HERMES_GIT_REF="${HERMES_GIT_REF}" \
    UV_BIN=/usr/local/bin/uv \
    UV_CACHE_DIR=/tmp/uv-cache \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    bash /tmp/fetch_slim_hermes.sh /opt/hermes-slim /opt/hermes-venv && \
    rm -rf /tmp/fetch_slim_hermes.sh /tmp/uv-cache

# 3. Copy bridge code + shared error definitions
COPY backend/__init__.py ./backend/__init__.py
COPY backend/errors.py ./backend/errors.py
COPY bridge ./bridge
COPY docker/agent-runtime/entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh && mkdir -p /data/bridge

ENV BRIDGE_HOST="0.0.0.0" \
    BRIDGE_PORT="19000" \
    BRIDGE_DATA_DIR="/data/bridge" \
    ACP_COMMAND="/opt/hermes-venv/bin/hermes --yolo acp" \
    HERMES_LOCKED_VERSION="0.23.1" \
    OPENVIKING_LOCKED_VERSION="0.5.6.2" \
    MAX_ACP_PROCESSES="6" \
    IDLE_TIMEOUT_MIN="30" \
    ACP_COLD_START_TIMEOUT_SEC="30" \
    OPENVIKING_URL="http://openviking:1933" \
    OPENVIKING_STRICT_REMOTE="true" \
    ENABLE_FAKE_LLM="false" \
    PYTHONUNBUFFERED="1"

EXPOSE 19000
VOLUME ["/data/bridge"]

HEALTHCHECK --interval=15s --timeout=5s --start-period=25s --retries=5 \
  CMD curl -sf http://127.0.0.1:19000/bridge/health >/dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/entrypoint.sh"]
