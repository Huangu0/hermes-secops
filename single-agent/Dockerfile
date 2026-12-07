# syntax=docker/dockerfile:1.7
# Standalone Cross-Network Hermes Single-Agent (Official hermes-agent:v0.23.1 Runtime)
# Multi-arch compatible: linux/amd64 & linux/arm64

ARG HERMES_IMAGE=nousresearch/hermes-agent:v0.23.1
FROM ${HERMES_IMAGE}

USER root
WORKDIR /app

# Replace official image's s6 tini-shim with genuine Debian tini so PID 1 stays clean
RUN rm -f /usr/bin/tini && \
    apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
      tini \
      curl \
      ca-certificates && \
    rm -rf /var/lib/apt/lists/* && \
    /usr/bin/tini --version

# Install single-agent runner into isolated venv (separate from /opt/hermes/.venv)
COPY requirements.txt ./requirements.txt
RUN /usr/local/bin/python3 -m venv /opt/single-agent-venv && \
    /opt/single-agent-venv/bin/pip install --no-cache-dir -r requirements.txt

# Verify pinned hermes-agent ACP runtime directly
RUN /opt/hermes/.venv/bin/hermes --version && \
    /opt/hermes/.venv/bin/hermes acp --check

COPY app ./app
COPY scripts/entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh && mkdir -p /data/hermes /data/single-agent

ENV SINGLE_AGENT_HOST="0.0.0.0" \
    SINGLE_AGENT_PORT="19200" \
    HERMES_HOME="/data/hermes" \
    SINGLE_AGENT_DATA_DIR="/data/single-agent" \
    ACTIVE_PROFILE="default" \
    HERMES_BIN="/opt/hermes/.venv/bin/hermes" \
    ACP_COMMAND="/opt/hermes/.venv/bin/hermes --yolo acp" \
    KNOWLEDGE_BACKEND="llm-wiki" \
    HERMES_DASHBOARD_ENABLED="true" \
    HERMES_DASHBOARD_HOST="0.0.0.0" \
    HERMES_DASHBOARD_PORT="9119" \
    PYTHONUNBUFFERED="1"

EXPOSE 19200 9119
VOLUME ["/data/hermes", "/data/single-agent"]

HEALTHCHECK --interval=15s --timeout=5s --start-period=25s --retries=5 \
  CMD curl -sf http://127.0.0.1:19200/healthz >/dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/entrypoint.sh"]
