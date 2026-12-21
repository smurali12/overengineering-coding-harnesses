#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PYTHONPATH="$PWD" TASKS_DIR="${TASKS_DIR:-$PWD/../tb_opencode/.local/terminal-bench/tasks}"
export HARBOR="${HARBOR:-$HOME/.local/share/uv/tools/harbor/bin/harbor}"
export PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
unset OPENAI_API_KEY CODEX_API_KEY OPENAI_BASE_URL CODEX_ACCESS_TOKEN CODEX_AUTH_JSON_PATH NATIVE_SECRETS
exec "$(dirname "$HARBOR")/python" -B run.py "${1:-plan}" --components
