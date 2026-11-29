#!/usr/bin/env bash
# Fetch and trim NousResearch/hermes-agent from ~378MB (27k+ files) down to minimal
# Python/ACP runtime (~48MB, ~2.8k files), then sync into an isolated Python 3.14 venv.
set -euo pipefail

TARGET_DIR="${1:-/tmp/hermes-slim}"
VENV_DIR="${2:-/tmp/hermes-venv}"
UV_BIN="${UV_BIN:-$(command -v uv || echo /tmp/uv-bin/uv)}"
HERMES_REPO="${HERMES_REPO:-https://github.com/NousResearch/hermes-agent.git}"
HERMES_GIT_REF="${HERMES_GIT_REF:-v0.23.1}"

if [ ! -x "$UV_BIN" ]; then
  mkdir -p "$(dirname "$UV_BIN")"
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$(dirname "$UV_BIN")" INSTALLER_NO_MODIFY_PATH=1 sh
fi

TMP_CLONE="$(mktemp -d /tmp/hermes-raw-XXXXXX)"
trap 'rm -rf "$TMP_CLONE"' EXIT

echo "[1/3] Shallow-fetching pinned NousResearch/hermes-agent (${HERMES_GIT_REF}) into $TMP_CLONE ..."
git init -q "$TMP_CLONE"
git -C "$TMP_CLONE" remote add origin "$HERMES_REPO"
git -C "$TMP_CLONE" fetch --depth 1 origin "$HERMES_GIT_REF"
git -C "$TMP_CLONE" checkout -q FETCH_HEAD

echo "[2/3] Trimming non-runtime bloat (.git, tests, apps, website, ui-tui, locales, optional-skills, media) ..."
rm -rf "$TARGET_DIR"
mkdir -p "$TARGET_DIR"

for d in acp_adapter agent cron gateway hermes_agent hermes_cli hermes_platform persistence plugins pm providers session_rules tools tui_gateway utils; do
  if [ -d "$TMP_CLONE/$d" ]; then
    cp -r "$TMP_CLONE/$d" "$TARGET_DIR/$d"
  fi
done

cp "$TMP_CLONE"/*.py \
   "$TMP_CLONE/pyproject.toml" \
   "$TMP_CLONE/uv.lock" \
   "$TMP_CLONE/.python-version" \
   "$TMP_CLONE/LICENSE" \
   "$TMP_CLONE/README.md" \
   "$TMP_CLONE/SOUL.md" \
   "$TARGET_DIR/"

rm -rf "$TARGET_DIR/plugins/hermes-achievements" "$TARGET_DIR/tools/neutts_samples"
find "$TARGET_DIR" -type d \( -name 'tests' -o -name 'docs' -o -name '__pycache__' \) -exec rm -rf {} + 2>/dev/null || true
find "$TARGET_DIR" -type f \( -name '*.png' -o -name '*.jpg' -o -name '*.jpeg' -o -name '*.gif' -o -name '*.wav' -o -name '*.mp3' -o -name '*.svg' \) -delete

echo "Slimmed hermes-agent size: $(du -sh "$TARGET_DIR" | cut -f1), files: $(find "$TARGET_DIR" -type f | wc -l)"

echo "[3/3] Syncing hermes-agent[acp,mcp] into $VENV_DIR (Python 3.14 via uv) ..."
export UV_CACHE_DIR="${UV_CACHE_DIR:-/tmp/uv-cache}"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-/tmp/uv-python}"
export UV_PROJECT_ENVIRONMENT="$VENV_DIR"
"$UV_BIN" sync --frozen --extra acp --extra mcp --directory "$TARGET_DIR"
"$VENV_DIR/bin/hermes" acp --check
echo "Ready: $VENV_DIR/bin/hermes --yolo acp"
