# syntax=docker/dockerfile:1.7
# Container: agent-runtime (Standalone Agent-Bridge + Official hermes-agent:v0.23.1 Runtime)
# Multi-arch compatible: linux/amd64 & linux/arm64

ARG HERMES_IMAGE=nousresearch/hermes-agent:v0.23.1
FROM ${HERMES_IMAGE}

USER root
WORKDIR /app

# Replace official image's s6 tini-shim.sh with genuine Debian tini so PID 1 never boots s6-overlay's built-in gateway/dashboard.
RUN rm -f /usr/bin/tini && \
    apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
      tini \
      git \
      curl \
      ca-certificates && \
    rm -rf /var/lib/apt/lists/* && \
    /usr/bin/tini --version && \
    git config --global user.name "Hermes SecOps Bridge" && \
    git config --global user.email "secops-bridge@local"

# 1. Install Agent-Bridge FastAPI runtime into isolated /opt/bridge-venv (separate from /opt/hermes/.venv)
COPY backend/requirements.txt ./requirements.txt
RUN /usr/local/bin/python3 -m venv /opt/bridge-venv && \
    /opt/bridge-venv/bin/pip install --no-cache-dir -r requirements.txt

# 2. Verify pinned official hermes-agent ACP runtime directly via sealed venv binary (bypasses /opt/hermes/bin/hermes s6 shim)
RUN /opt/hermes/.venv/bin/hermes --version && \
    /opt/hermes/.venv/bin/hermes acp --check

# 3. Copy bridge code + shared error definitions
COPY backend/__init__.py ./backend/__init__.py
COPY backend/errors.py ./backend/errors.py
COPY bridge ./bridge
COPY profiles_catalog ./profiles_catalog
COPY docker/agent-runtime/entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh && mkdir -p /data/bridge

ENV BRIDGE_HOST="0.0.0.0" \
    BRIDGE_PORT="19000" \
    BRIDGE_DATA_DIR="/data/bridge" \
    HERMES_HOME="/data/bridge" \
    HERMES_WRITE_SAFE_ROOT="/data/bridge" \
    HERMES_BIN="/opt/hermes/.venv/bin/hermes" \
    ACP_COMMAND="/opt/hermes/.venv/bin/hermes --yolo acp" \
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
