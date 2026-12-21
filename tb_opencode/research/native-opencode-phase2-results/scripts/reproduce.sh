#!/bin/sh
set -eu
export PYTHONDONTWRITEBYTECODE=1 MPLBACKEND=Agg
case "$#" in
  0) output=$(mktemp -d) ;;
  1) mkdir -p "$1"; output=$(cd "$1" && pwd) ;;
  *) echo "Usage: sh scripts/reproduce.sh [empty-output-directory]" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
python - "$output" <<'PY'
from pathlib import Path
import sys
if any(Path(sys.argv[1]).iterdir()):
    raise SystemExit('Output directory must be empty')
PY
python -m unittest discover -s tests -v
python scripts/analyze.py "$output"
python scripts/tables.py "$output"
python scripts/figures.py "$output"
python scripts/compare.py "$output"
printf 'Reproduced analysis in %s\n' "$output"
