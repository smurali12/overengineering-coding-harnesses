#!/bin/bash
set -eu
cd "$(dirname "$0")"
unset OPENAI_API_KEY
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$PWD/.." HARBOR_TELEMETRY=0
export TASKS_DIR="${TASKS_DIR:-$HOME/terminal-bench/tasks}"
export HARBOR="${HARBOR:-harbor}"
export AGENT_CWD="${AGENT_CWD:-$(mktemp -d "${TMPDIR:-/tmp}/tb_agent_workspace.XXXXXX")}"
test "$(git -C "$TASKS_DIR" rev-parse HEAD)" = 4070d6cef56a7d20cb5dc98d5e10ada88a6b9440
test "$("$HARBOR" --version)" = 0.28.0
docker info --format 'CPUs={{.NCPU}} Mem={{.MemTotal}}'
codex login status 2>&1 | grep -i chatgpt
exec caffeinate -i python3 -u orchestrate_codex.py >>orch.log 2>&1
