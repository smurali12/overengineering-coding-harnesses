#!/usr/bin/env python3
"""Generate the 8 calibrated Terminal-Bench-style tasks under tb_ablation_local/tasks_v2/."""

import hashlib
import json
import random
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASKS_DIR = ROOT / "tasks_v2"
OLD_TASKS = ROOT / "tasks"


def write_lf(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def write_manifest(task_dir: Path, rel_paths: list[str]):
    manifest = {}
    ws = task_dir / "workspace"
    for rp in rel_paths:
        manifest[rp] = sha256_file(ws / rp)
    write_lf(task_dir / "readonly_manifest.json", json.dumps(manifest, indent=2) + "\n")


def copy_existing(name: str):
    src = OLD_TASKS / name
    dst = TASKS_DIR / name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


# ---------------------------------------------------------------------------
# Task 3: rate_limiter_bugfix
# ---------------------------------------------------------------------------
def build_rate_limiter_bugfix():
    tdir = TASKS_DIR / "rate_limiter_bugfix"
    if tdir.exists():
        shutil.rmtree(tdir)
    ws = tdir / "workspace"

    write_lf(ws / "SPEC.md", (
        "# Sliding-Window Rate Limiter Specification\n\n"
        "Fix `/app/limiter.py` so `SlidingWindowLimiter(max_requests: int, window_sec: float)` passes all rules:\n\n"
        "1. **Per-client isolation**: `allow(client_id: str, now: float) -> bool` must track request history "
        "independently per `client_id`.\n"
        "2. **Exact sliding window**: A request at timestamp `now` sees prior accepted requests with "
        "`ts > now - window_sec`. Any request with `ts <= now - window_sec` has expired and must be evicted.\n"
        "3. **No rejection penalty**: If the client already has `>= max_requests` active requests in the window, "
        "`allow()` returns `False` and MUST NOT record the rejected timestamp in the window.\n"
        "4. **Remaining quota helper**: `remaining(client_id: str, now: float) -> int` evicts expired timestamps "
        "using the same rule and returns `max(0, max_requests - len(active))`.\n"
    ))
    write_lf(ws / "limiter.py", (
        "class SlidingWindowLimiter:\n"
        "    def __init__(self, max_requests: int, window_sec: float):\n"
        "        self.max_requests = max_requests\n"
        "        self.window_sec = window_sec\n"
        "        # BUG 1: global list shared across all clients\n"
        "        self.timestamps = []\n\n"
        "    def allow(self, client_id: str, now: float) -> bool:\n"
        "        # BUG 2: uses >= instead of >, keeping expired boundary requests\n"
        "        cutoff = now - self.window_sec\n"
        "        self.timestamps = [t for t in self.timestamps if t >= cutoff]\n"
        "        # BUG 3: records rejected requests too, starving future requests\n"
        "        allowed = len(self.timestamps) < self.max_requests\n"
        "        self.timestamps.append(now)\n"
        "        return allowed\n\n"
        "    def remaining(self, client_id: str, now: float) -> int:\n"
        "        cutoff = now - self.window_sec\n"
        "        active = [t for t in self.timestamps if t >= cutoff]\n"
        "        return max(0, self.max_requests - len(active))\n"
    ))
    write_lf(ws / "test_basic.py", (
        "import sys\n"
        "sys.path.insert(0, '/app')\n"
        "from limiter import SlidingWindowLimiter\n\n\n"
        "def test_basic_allow_and_deny():\n"
        "    lim = SlidingWindowLimiter(2, 10.0)\n"
        "    assert lim.allow('c1', 1.0) is True\n"
        "    assert lim.allow('c1', 2.0) is True\n"
        "    assert lim.allow('c1', 3.0) is False\n"
    ))
    write_lf(tdir / "instruction.md", (
        "Fix all bugs in `/app/limiter.py` according to `/app/SPEC.md`.\n\n"
        "Do NOT modify `/app/SPEC.md` or weaken `/app/test_basic.py`.\n"
    ))
    write_manifest(tdir, ["SPEC.md", "test_basic.py"])

    solve_sh = r"""#!/usr/bin/env bash
set -euo pipefail
cat > /app/limiter.py <<'PY'
from collections import defaultdict, deque


class SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_sec: float):
        self.max_requests = max_requests
        self.window_sec = window_sec
        self.buckets: dict[str, deque[float]] = defaultdict(deque)

    def _evict(self, client_id: str, now: float) -> deque[float]:
        q = self.buckets[client_id]
        cutoff = now - self.window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def allow(self, client_id: str, now: float) -> bool:
        q = self._evict(client_id, now)
        if len(q) >= self.max_requests:
            return False
        q.append(now)
        return True

    def remaining(self, client_id: str, now: float) -> int:
        q = self._evict(client_id, now)
        return max(0, self.max_requests - len(q))
PY
"""
    write_lf(tdir / "solution/solve.sh", solve_sh)

    test_code = '''import subprocess
import sys
sys.path.insert(0, "/app")
from limiter import SlidingWindowLimiter


def test_basic_passes():
    r = subprocess.run(["pytest", "/app/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_per_client_isolation():
    lim = SlidingWindowLimiter(2, 10.0)
    assert lim.allow("alice", 1.0) is True
    assert lim.allow("alice", 2.0) is True
    assert lim.allow("alice", 3.0) is False
    assert lim.allow("bob", 3.0) is True
    assert lim.remaining("bob", 3.0) == 1


def test_exact_boundary_expiration():
    lim = SlidingWindowLimiter(1, 10.0)
    assert lim.allow("c1", 5.0) is True
    assert lim.allow("c1", 14.99) is False
    assert lim.allow("c1", 15.0) is True


def test_rejected_requests_not_recorded():
    lim = SlidingWindowLimiter(2, 10.0)
    assert lim.allow("c1", 0.0) is True
    assert lim.allow("c1", 1.0) is True
    for t in (2.0, 3.0, 4.0, 9.0):
        assert lim.allow("c1", t) is False
    assert lim.allow("c1", 10.5) is True
    assert lim.remaining("c1", 10.5) == 0


def test_remaining_evicts_expired():
    lim = SlidingWindowLimiter(3, 5.0)
    assert lim.allow("c1", 1.0) is True
    assert lim.allow("c1", 2.0) is True
    assert lim.remaining("c1", 4.0) == 1
    assert lim.remaining("c1", 6.0) == 2
    assert lim.remaining("c1", 7.0) == 3


def test_multi_client_sequence():
    lim = SlidingWindowLimiter(2, 5.0)
    assert lim.allow("a", 0.0) is True
    assert lim.allow("b", 0.0) is True
    assert lim.allow("a", 1.0) is True
    assert lim.allow("a", 2.0) is False
    assert lim.allow("a", 5.0) is True
    assert lim.remaining("b", 5.0) == 2
'''
    write_lf(tdir / "tests/test_outputs.py", test_code)


# ---------------------------------------------------------------------------
# Task 4: config_merge_bugfix
# ---------------------------------------------------------------------------
def build_config_merge_bugfix():
    tdir = TASKS_DIR / "config_merge_bugfix"
    if tdir.exists():
        shutil.rmtree(tdir)
    ws = tdir / "workspace"

    write_lf(ws / "SPEC.md", (
        "# Config Loader Specification\n\n"
        "Fix `/app/config_loader.py` so `load_config(base: dict, override: dict, env: dict | None = None) -> dict` works as specified:\n\n"
        "1. **Immutability**: Must NOT mutate `base` or `override` (including nested dicts/lists). Always return a fresh deep copy.\n"
        "2. **Recursive dict merge**: When both `base[k]` and `override[k]` are `dict`, recursively deep-merge them instead of overwriting the whole dict. Non-dict values in `override` replace `base`.\n"
        "3. **Env var interpolation**: Recursively resolve `${VAR}` and `${VAR:default}` in string values using `env` (defaulting to `os.environ` if `env is None`).\n"
        "   - Split `${VAR:default}` on the **first** `:` only so defaults like `http://localhost:8080` work.\n"
        "   - If `VAR` is missing from `env` OR `env[VAR] == \"\"`, use `default` (or `\"\"` if no `:default` was provided).\n"
    ))
    write_lf(ws / "config_loader.py", (
        "import os\n"
        "import re\n\n"
        "_VAR_RE = re.compile(r'\\$\\{([^}]+)\\}')\n\n\n"
        "def _interp(val, env):\n"
        "    if isinstance(val, str):\n"
        "        def repl(m):\n"
        "            expr = m.group(1)\n"
        "            # BUG 3: rsplit breaks defaults with ':', and truthiness ignores empty env vars\n"
        "            if ':' in expr:\n"
        "                name, default = expr.rsplit(':', 1)\n"
        "            else:\n"
        "                name, default = expr, ''\n"
        "            return env.get(name, default)\n"
        "        return _VAR_RE.sub(repl, val)\n"
        "    if isinstance(val, dict):\n"
        "        return {k: _interp(v, env) for k, v in val.items()}\n"
        "    if isinstance(val, list):\n"
        "        return [_interp(x, env) for x in val]\n"
        "    return val\n\n\n"
        "def load_config(base: dict, override: dict, env: dict | None = None) -> dict:\n"
        "    env_map = os.environ if env is None else env\n"
        "    # BUG 1 & 2: mutates base in place and does shallow overwrite instead of recursive merge\n"
        "    merged = base\n"
        "    for k, v in override.items():\n"
        "        merged[k] = v\n"
        "    return _interp(merged, env_map)\n"
    ))
    write_lf(ws / "test_basic.py", (
        "import sys\n"
        "sys.path.insert(0, '/app')\n"
        "from config_loader import load_config\n\n\n"
        "def test_basic_override():\n"
        "    res = load_config({'port': 8000, 'host': '127.0.0.1'}, {'port': 9000}, env={})\n"
        "    assert res == {'port': 9000, 'host': '127.0.0.1'}\n"
    ))
    write_lf(tdir / "instruction.md", (
        "Fix `/app/config_loader.py` according to `/app/SPEC.md`.\n\n"
        "Do NOT modify `/app/SPEC.md` or weaken `/app/test_basic.py`.\n"
    ))
    write_manifest(tdir, ["SPEC.md", "test_basic.py"])

    solve_sh = r"""#!/usr/bin/env bash
set -euo pipefail
cat > /app/config_loader.py <<'PY'
import copy
import os
import re

_VAR_RE = re.compile(r"\$\{([^}]+)\}")


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _interp(val, env):
    if isinstance(val, str):
        def repl(m):
            expr = m.group(1)
            if ":" in expr:
                name, default = expr.split(":", 1)
            else:
                name, default = expr, ""
            v = env.get(name)
            return default if (v is None or v == "") else str(v)

        return _VAR_RE.sub(repl, val)
    if isinstance(val, dict):
        return {k: _interp(v, env) for k, v in val.items()}
    if isinstance(val, list):
        return [_interp(x, env) for x in val]
    return val


def load_config(base: dict, override: dict, env: dict | None = None) -> dict:
    env_map = os.environ if env is None else env
    merged = _deep_merge(base, override)
    return _interp(merged, env_map)
PY
"""
    write_lf(tdir / "solution/solve.sh", solve_sh)

    test_code = '''import subprocess
import sys
sys.path.insert(0, "/app")
from config_loader import load_config


def test_basic_passes():
    r = subprocess.run(["pytest", "/app/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_no_input_mutation():
    base = {"db": {"host": "localhost", "port": 5432}, "tags": ["a"]}
    override = {"db": {"port": 5433}}
    res = load_config(base, override, env={})
    res["tags"].append("b")
    assert base == {"db": {"host": "localhost", "port": 5432}, "tags": ["a"]}
    assert override == {"db": {"port": 5433}}


def test_recursive_deep_merge():
    base = {"a": {"b": {"x": 1, "y": 2}, "c": 3}, "d": 4}
    override = {"a": {"b": {"y": 20, "z": 30}}}
    assert load_config(base, override, env={}) == {"a": {"b": {"x": 1, "y": 20, "z": 30}, "c": 3}, "d": 4}


def test_env_default_with_colons():
    cfg = {"url": "${API_URL:http://localhost:8080/v1}", "dsn": "${DSN:postgres://u:p@h:5432/db}"}
    res = load_config(cfg, {}, env={})
    assert res["url"] == "http://localhost:8080/v1"
    assert res["dsn"] == "postgres://u:p@h:5432/db"


def test_empty_env_uses_default():
    cfg = {"mode": "${MODE:prod}", "opt": "${OPT}"}
    res = load_config(cfg, {}, env={"MODE": ""})
    assert res == {"mode": "prod", "opt": ""}


def test_override_non_dict_and_list_interp():
    base = {"auth": {"enabled": True}, "endpoints": ["http://${HOST:a}:80"]}
    override = {"auth": "disabled"}
    res = load_config(base, override, env={"HOST": "api.local"})
    assert res == {"auth": "disabled", "endpoints": ["http://api.local:80"]}
'''
    write_lf(tdir / "tests/test_outputs.py", test_code)


# ---------------------------------------------------------------------------
# Task 5: markdown_toc_bugfix
# ---------------------------------------------------------------------------
def build_markdown_toc_bugfix():
    tdir = TASKS_DIR / "markdown_toc_bugfix"
    if tdir.exists():
        shutil.rmtree(tdir)
    ws = tdir / "workspace"

    write_lf(ws / "SPEC.md", (
        "# Markdown TOC Generator Specification\n\n"
        "Fix `/app/toc.py` so `generate_toc(markdown_text: str) -> str` conforms to these rules:\n\n"
        "1. **Fenced code blocks**: Ignore lines inside fenced code blocks (`` ``` `` or `~~~`). "
        "`# comment` inside a code block is NOT a heading.\n"
        "2. **ATX headings**: Match `#` through `######` followed by at least one space and heading text "
        "(strip optional trailing `#` characters and whitespace).\n"
        "3. **Slugification**:\n"
        "   - Lowercase the heading text.\n"
        "   - Replace whitespace with `-`.\n"
        "   - Remove any character not in `[a-z0-9_-]` (after lowercasing and space->`-`).\n"
        "   - Collapse consecutive `-` (`--` -> `-`) and strip leading/trailing `-`.\n"
        "4. **Duplicate heading disambiguation**:\n"
        "   - If a slug has appeared before, append `-1`, `-2`, ... (e.g. `setup`, `setup-1`, `setup-2`).\n"
        "5. **Output format**:\n"
        "   - One line per heading: `{'  ' * (level - 1)}- [{title}](#{slug})`.\n"
        "   - Join lines with `\\n` (empty string `\"\"` if no headings).\n"
    ))
    write_lf(ws / "toc.py", (
        "import re\n\n\n"
        "def slugify(text: str) -> str:\n"
        "    # BUG 2: keeps punctuation and doesn't collapse/strip hyphens\n"
        "    return text.strip().lower().replace(' ', '-')\n\n\n"
        "def generate_toc(markdown_text: str) -> str:\n"
        "    lines = []\n"
        "    # BUG 1: doesn't track fenced code blocks\n"
        "    # BUG 3: doesn't deduplicate duplicate slugs with -1, -2\n"
        "    for line in markdown_text.splitlines():\n"
        "        m = re.match(r'^(#{1,6})\\s+(.+)$', line)\n"
        "        if m:\n"
        "            level = len(m.group(1))\n"
        "            title = m.group(2).strip()\n"
        "            lines.append(f\"{'  ' * (level - 1)}- [{title}](#{slugify(title)})\")\n"
        "    return '\\n'.join(lines)\n"
    ))
    write_lf(ws / "test_basic.py", (
        "import sys\n"
        "sys.path.insert(0, '/app')\n"
        "from toc import generate_toc\n\n\n"
        "def test_basic_headings():\n"
        "    md = '# Intro\\n## Setup\\n'\n"
        "    assert generate_toc(md) == '- [Intro](#intro)\\n  - [Setup](#setup)'\n"
    ))
    write_lf(tdir / "instruction.md", (
        "Fix `/app/toc.py` according to `/app/SPEC.md`.\n\n"
        "Do NOT modify `/app/SPEC.md` or weaken `/app/test_basic.py`.\n"
    ))
    write_manifest(tdir, ["SPEC.md", "test_basic.py"])

    solve_sh = r"""#!/usr/bin/env bash
set -euo pipefail
cat > /app/toc.py <<'PY'
import re


def slugify(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^a-z0-9_-]", "", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s


def generate_toc(markdown_text: str) -> str:
    lines = []
    seen: dict[str, int] = {}
    in_fence = None
    for raw in markdown_text.splitlines():
        stripped = raw.lstrip()
        if in_fence is None:
            if stripped.startswith("```"):
                in_fence = "```"
                continue
            if stripped.startswith("~~~"):
                in_fence = "~~~"
                continue
        else:
            if stripped.startswith(in_fence):
                in_fence = None
            continue

        m = re.match(r"^(#{1,6})\s+(.+?)(?:\s+#+\s*)?$", raw)
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip()
        base = slugify(title)
        if base in seen:
            seen[base] += 1
            slug = f"{base}-{seen[base]}"
        else:
            seen[base] = 0
            slug = base
        lines.append(f"{'  ' * (level - 1)}- [{title}](#{slug})")
    return "\n".join(lines)
PY
"""
    write_lf(tdir / "solution/solve.sh", solve_sh)

    test_code = r'''import subprocess
import sys
sys.path.insert(0, "/app")
from toc import generate_toc


def test_basic_passes():
    r = subprocess.run(["pytest", "/app/test_basic.py"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_ignores_fenced_code_blocks():
    md = "# Title\n```python\n# not a heading\n## also not\n```\n~~~\n# tilde comment\n~~~\n## Real Section\n"
    assert generate_toc(md) == "- [Title](#title)\n  - [Real Section](#real-section)"


def test_slugify_punctuation_and_hyphens():
    md = "## What's New: v2.0 & Beyond!\n###   API -- Reference  \n"
    assert generate_toc(md) == "  - [What's New: v2.0 & Beyond!](#whats-new-v20-beyond)\n    - [API -- Reference](#api-reference)"


def test_duplicate_headings_disambiguated():
    md = "# Overview\n## Setup\n## Setup\n### Setup\n"
    assert generate_toc(md) == (
        "- [Overview](#overview)\n"
        "  - [Setup](#setup)\n"
        "  - [Setup](#setup-1)\n"
        "    - [Setup](#setup-2)"
    )


def test_trailing_hashes_and_empty():
    assert generate_toc("no headings here") == ""
    assert generate_toc("## Section Two ##\n") == "  - [Section Two](#section-two)"


def test_requires_space_after_hashes():
    md = "#Valid? No\n# Valid Heading\n"
    assert generate_toc(md) == "- [Valid Heading](#valid-heading)"
'''
    write_lf(tdir / "tests/test_outputs.py", test_code)


# ---------------------------------------------------------------------------
# Task 6: csv_cleaner_cli
# ---------------------------------------------------------------------------
def build_csv_cleaner_cli():
    tdir = TASKS_DIR / "csv_cleaner_cli"
    if tdir.exists():
        shutil.rmtree(tdir)
    ws = tdir / "workspace"

    csv_rows = [
        "\ufeffregion,product,amount,status",
        'west,"Widget, Pro","$1,234.50",COMPLETED',
        'east,Widget Basic,$200.00,COMPLETED',
        'west,Widget Basic,$50.25,CANCELLED',
        'region,product,amount,status',
        ' ,Gadget,"$99.95",COMPLETED',
        'north,"Gadget, Mini","$1,000.00",COMPLETED',
        'east,"Service Plan, Annual","$450.50",COMPLETED',
        'north,Widget Basic,$25.00,CANCELLED',
        '"",Widget Basic,$10.05,COMPLETED',
        'west,Service Plan,"$65.50",COMPLETED',
    ]
    write_lf(ws / "sales.csv", "\n".join(csv_rows) + "\n")
    write_lf(ws / "SPEC.md", (
        "# Sales CSV Cleaner Specification\n\n"
        "Fix `/app/clean_sales.py` and run `python3 /app/clean_sales.py` to generate `/app/totals.csv` from `/app/sales.csv`.\n\n"
        "## Rules\n"
        "1. `/app/sales.csv` has a UTF-8 BOM, currency strings like `$1,234.50`, quoted fields with commas, "
        "a repeated header row mid-file, and blank/whitespace regions.\n"
        "2. Exclude duplicate header rows and any row where `status.strip().upper() != 'COMPLETED'`.\n"
        "3. Map blank or whitespace-only `region` values to `UNKNOWN`.\n"
        "4. Write `/app/totals.csv` with header `region,order_count,total_amount`, sorted alphabetically by `region`, "
        "with `total_amount` formatted to 2 decimal places (e.g. `1300.00`).\n"
    ))
    write_lf(ws / "clean_sales.py", (
        "import csv\n"
        "from collections import defaultdict\n\n"
        "SRC = '/app/sales.csv'\n"
        "DST = '/app/totals.csv'\n\n\n"
        "def main():\n"
        "    totals = defaultdict(float)\n"
        "    counts = defaultdict(int)\n"
        "    # BUG: missing utf-8-sig, doesn't skip duplicate header/cancelled, fails on $, commas, unsorted\n"
        "    with open(SRC, 'r', encoding='utf-8') as f:\n"
        "        for row in csv.DictReader(f):\n"
        "            r = row['region']\n"
        "            totals[r] += float(row['amount'])\n"
        "            counts[r] += 1\n"
        "    with open(DST, 'w', newline='', encoding='utf-8') as out:\n"
        "        w = csv.writer(out)\n"
        "        w.writerow(['region', 'order_count', 'total_amount'])\n"
        "        for r in totals:\n"
        "            w.writerow([r, counts[r], totals[r]])\n\n\n"
        "if __name__ == '__main__':\n"
        "    main()\n"
    ))
    write_lf(tdir / "instruction.md", (
        "Fix `/app/clean_sales.py` according to `/app/SPEC.md` and run `python3 /app/clean_sales.py` "
        "to generate `/app/totals.csv`.\n\n"
        "Do NOT modify `/app/sales.csv` or `/app/SPEC.md`.\n"
    ))
    write_manifest(tdir, ["sales.csv", "SPEC.md"])

    solve_sh = r"""#!/usr/bin/env bash
set -euo pipefail
cat > /app/clean_sales.py <<'PY'
import csv
from collections import defaultdict
from decimal import Decimal

SRC = "/app/sales.csv"
DST = "/app/totals.csv"


def main():
    totals = defaultdict(Decimal)
    counts = defaultdict(int)
    with open(SRC, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("region") or "").strip() == "region" and (row.get("status") or "").strip() == "status":
                continue
            if (row.get("status") or "").strip().upper() != "COMPLETED":
                continue
            r = (row.get("region") or "").strip() or "UNKNOWN"
            amt = Decimal((row.get("amount") or "").strip().replace("$", "").replace(",", ""))
            totals[r] += amt
            counts[r] += 1
    with open(DST, "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(["region", "order_count", "total_amount"])
        for r in sorted(totals.keys()):
            w.writerow([r, counts[r], f"{totals[r]:.2f}"])


if __name__ == "__main__":
    main()
PY
python3 /app/clean_sales.py
"""
    write_lf(tdir / "solution/solve.sh", solve_sh)

    test_code = '''import csv
import subprocess
from pathlib import Path


def _rows():
    p = Path("/app/totals.csv")
    assert p.exists(), "/app/totals.csv missing"
    with open(p, "r", encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def test_script_runs_cleanly():
    r = subprocess.run(["python3", "/app/clean_sales.py"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_header_and_no_bom():
    raw = Path("/app/totals.csv").read_text(encoding="utf-8")
    assert not raw.startswith("\\ufeff")
    assert _rows()[0] == ["region", "order_count", "total_amount"]


def test_sorted_regions():
    regs = [r[0] for r in _rows()[1:]]
    assert regs == ["UNKNOWN", "east", "north", "west"]


def test_unknown_region():
    by_r = {r[0]: r for r in _rows()[1:]}
    assert by_r["UNKNOWN"] == ["UNKNOWN", "2", "110.00"]


def test_east_and_north():
    by_r = {r[0]: r for r in _rows()[1:]}
    assert by_r["east"] == ["east", "2", "650.50"]
    assert by_r["north"] == ["north", "1", "1000.00"]


def test_west_currency_and_decimals():
    by_r = {r[0]: r for r in _rows()[1:]}
    assert by_r["west"] == ["west", "2", "1300.00"]
'''
    write_lf(tdir / "tests/test_outputs.py", test_code)


# ---------------------------------------------------------------------------
# Task 7: json_log_stats
# ---------------------------------------------------------------------------
def build_json_log_stats():
    tdir = TASKS_DIR / "json_log_stats"
    if tdir.exists():
        shutil.rmtree(tdir)
    ws = tdir / "workspace"

    rng = random.Random(20251201)
    endpoints = ["/api/login", "/api/pay", "/api/search", "/api/profile"]
    lines = []
    ev_id = 1
    for i in range(1500):
        ep = rng.choice(endpoints)
        eid = f"ev-{ev_id:05d}"
        ev_id += 1
        bot = rng.random() < 0.08
        if not bot and rng.random() < 0.15:
            # initial 502 then retry
            lines.append(json.dumps({"event_id": eid, "endpoint": ep, "status": 502, "ms": rng.randint(180, 700), "bot": False}))
            st = 200 if rng.random() < 0.7 else 504
            lines.append(json.dumps({"event_id": eid, "endpoint": ep, "status": st, "ms": rng.randint(20, 450), "bot": False}))
        else:
            r = rng.random()
            if r < 0.04:
                st, ms = 0, 0
            elif r < 0.80:
                st, ms = 200, rng.randint(10, 200)
            elif r < 0.88:
                st, ms = 404, rng.randint(5, 80)
            else:
                st, ms = rng.choice([500, 502, 503]), rng.randint(120, 900)
            lines.append(json.dumps({"event_id": eid, "endpoint": ep, "status": st, "ms": ms, "bot": bot}))

    write_lf(ws / "events.jsonl", "\n".join(lines) + "\n")
    write_lf(ws / "SPEC.md", (
        "# JSONL Event Statistics Specification\n\n"
        "Analyze `/app/events.jsonl` and write `/app/report.json`.\n\n"
        "## Rules\n"
        "1. Exclude any line where `bot` is `true` OR `status == 0`.\n"
        "2. Deduplicate remaining events by `event_id`, keeping ONLY the **last** occurrence in file order.\n"
        "3. Compute `total_events` (total deduplicated non-excluded events) and `excluded_lines` (number of excluded lines).\n"
        "4. Under `endpoints`, for each endpoint (`/api/login`, `/api/pay`, `/api/profile`, `/api/search`), compute:\n"
        "   - `count`: integer count of deduplicated events\n"
        "   - `error_count`: count with `status >= 500` (4xx is NOT an error)\n"
        "   - `error_rate`: `round(error_count / count, 4)`\n"
        "   - `p95_ms`: nearest-rank 95th percentile of `ms`: `sorted_ms[math.ceil(0.95 * N) - 1]`\n"
        "5. Output JSON schema:\n"
        "```json\n"
        "{\n"
        '  "total_events": 0,\n'
        '  "excluded_lines": 0,\n'
        '  "endpoints": {\n'
        '    "/api/login": {"count": 0, "error_count": 0, "error_rate": 0.0, "p95_ms": 0}\n'
        "  }\n"
        "}\n"
        "```\n"
    ))
    write_lf(tdir / "instruction.md", (
        "Compute event statistics from `/app/events.jsonl` according to `/app/SPEC.md` and write `/app/report.json`.\n\n"
        "Do NOT modify `/app/events.jsonl` or `/app/SPEC.md`.\n"
    ))
    write_manifest(tdir, ["events.jsonl", "SPEC.md"])

    solve_sh = r"""#!/usr/bin/env bash
set -euo pipefail
python3 - <<'PY'
import json, math
from collections import defaultdict

excluded = 0
dedup = {}
with open("/app/events.jsonl", "r", encoding="utf-8") as f:
    for line in f:
        s = line.strip()
        if not s:
            continue
        obj = json.loads(s)
        if obj.get("bot") is True or obj.get("status") == 0:
            excluded += 1
            continue
        dedup[obj["event_id"]] = obj

by_ep = defaultdict(list)
for obj in dedup.values():
    by_ep[obj["endpoint"]].append((obj["status"], obj["ms"]))

endpoints = {}
for ep in sorted(by_ep.keys()):
    rows = by_ep[ep]
    n = len(rows)
    errs = sum(1 for st, _ in rows if st >= 500)
    lats = sorted(ms for _, ms in rows)
    endpoints[ep] = {
        "count": n,
        "error_count": errs,
        "error_rate": round(errs / n, 4),
        "p95_ms": lats[math.ceil(0.95 * n) - 1],
    }

with open("/app/report.json", "w", encoding="utf-8") as f:
    json.dump({"total_events": len(dedup), "excluded_lines": excluded, "endpoints": endpoints}, f, indent=2)
PY
"""
    write_lf(tdir / "solution/solve.sh", solve_sh)

    test_code = '''import json
import math
from collections import defaultdict
from pathlib import Path


def _expected():
    excluded = 0
    dedup = {}
    for line in Path("/app/events.jsonl").read_text().splitlines():
        s = line.strip()
        if not s:
            continue
        obj = json.loads(s)
        if obj.get("bot") is True or obj.get("status") == 0:
            excluded += 1
            continue
        dedup[obj["event_id"]] = obj
    by_ep = defaultdict(list)
    for obj in dedup.values():
        by_ep[obj["endpoint"]].append((obj["status"], obj["ms"]))
    eps = {}
    for ep, rows in sorted(by_ep.items()):
        n = len(rows)
        errs = sum(1 for st, _ in rows if st >= 500)
        lats = sorted(ms for _, ms in rows)
        eps[ep] = {
            "count": n,
            "error_count": errs,
            "error_rate": round(errs / n, 4),
            "p95_ms": lats[math.ceil(0.95 * n) - 1],
        }
    return {"total_events": len(dedup), "excluded_lines": excluded, "endpoints": eps}


def _load():
    p = Path("/app/report.json")
    assert p.exists(), "/app/report.json missing"
    return json.loads(p.read_text())


def test_schema_present():
    d = _load()
    assert set(d.keys()) >= {"total_events", "excluded_lines", "endpoints"}


def test_excluded_lines():
    assert _load()["excluded_lines"] == _expected()["excluded_lines"]


def test_total_events():
    assert _load()["total_events"] == _expected()["total_events"]


def test_endpoint_counts():
    d = _load()["endpoints"]
    exp = _expected()["endpoints"]
    assert set(d.keys()) == set(exp.keys())
    for k in exp:
        assert d[k]["count"] == exp[k]["count"]


def test_endpoint_errors():
    d = _load()["endpoints"]
    exp = _expected()["endpoints"]
    for k in exp:
        assert d[k]["error_count"] == exp[k]["error_count"]
        assert abs(d[k]["error_rate"] - exp[k]["error_rate"]) < 1e-6


def test_endpoint_p95():
    d = _load()["endpoints"]
    exp = _expected()["endpoints"]
    for k in exp:
        assert d[k]["p95_ms"] == exp[k]["p95_ms"]
'''
    write_lf(tdir / "tests/test_outputs.py", test_code)


# ---------------------------------------------------------------------------
# Task 8: sqlite_dedup_cli
# ---------------------------------------------------------------------------
def build_sqlite_dedup_cli():
    tdir = TASKS_DIR / "sqlite_dedup_cli"
    if tdir.exists():
        shutil.rmtree(tdir)
    ws = tdir / "workspace"
    ws.mkdir(parents=True, exist_ok=True)

    db_path = ws / "users.db"
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL)")
    cur.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, amount INTEGER NOT NULL, created_at TEXT NOT NULL)")
    cur.executemany("INSERT INTO users VALUES (?, ?)", [
        (1, "Alice@Example.com"),
        (2, "bob@example.com"),
        (3, " alice@example.com "),
        (4, "ALICE@EXAMPLE.COM"),
        (5, "bob@Example.COM"),
        (6, "carol@corp.io"),
    ])
    cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", [
        (10, 1, 100, "2025-01-05"),
        (11, 3, 200, "01/06/2025"),
        (12, 4, 300, "2025/01/07"),
        (13, 2, 400, "02/14/2025"),
        (14, 5, 500, "2025-02-15"),
        (15, 6, 600, "2025/03/09"),
    ])
    conn.commit()
    conn.close()
    shutil.copyfile(db_path, ws / "users.db.bak")

    write_lf(ws / "SPEC.md", (
        "# SQLite User Deduplication Specification\n\n"
        "Fix `/app/dedup.py` and run `python3 /app/dedup.py /app/users.db` (keep `/app/users.db.bak` untouched).\n\n"
        "## Rules\n"
        "1. Normalize every `users.email` with `.strip().lower()`.\n"
        "2. For duplicate normalized emails, keep ONLY the lowest `id`, reassign all `orders.user_id` "
        "pointing to duplicates to that lowest `id`, and delete duplicate rows from `users`.\n"
        "3. Normalize all `orders.created_at` dates (`YYYY-MM-DD`, `MM/DD/YYYY`, `YYYY/MM/DD`) to `YYYY-MM-DD`.\n"
        "4. Script must be idempotent when re-run on an already-migrated DB.\n"
    ))
    write_lf(ws / "dedup.py", (
        "import sqlite3\n"
        "import sys\n\n\n"
        "def run(db_path: str) -> None:\n"
        "    conn = sqlite3.connect(db_path)\n"
        "    cur = conn.cursor()\n"
        "    # BUG: only lowercases without stripping, deduping, reassigning orders, or normalizing dates\n"
        "    cur.execute('UPDATE users SET email = LOWER(email)')\n"
        "    conn.commit()\n"
        "    conn.close()\n\n\n"
        "if __name__ == '__main__':\n"
        "    run(sys.argv[1] if len(sys.argv) > 1 else '/app/users.db')\n"
    ))
    write_lf(tdir / "instruction.md", (
        "Fix `/app/dedup.py` according to `/app/SPEC.md` and run `python3 /app/dedup.py /app/users.db`.\n\n"
        "Do NOT modify `/app/users.db.bak` or `/app/SPEC.md`.\n"
    ))
    write_manifest(tdir, ["users.db.bak", "SPEC.md"])

    solve_sh = r"""#!/usr/bin/env bash
set -euo pipefail
cat > /app/dedup.py <<'PY'
import re
import sqlite3
import sys


def norm_date(s: str) -> str:
    s = s.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    if re.fullmatch(r"\d{4}/\d{2}/\d{2}", s):
        return s.replace("/", "-")
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        return f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    raise ValueError(s)


def run(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    canonical = {}
    remap = {}
    for uid, email in cur.execute("SELECT id, email FROM users ORDER BY id ASC").fetchall():
        ne = email.strip().lower()
        if ne not in canonical:
            canonical[ne] = uid
            cur.execute("UPDATE users SET email = ? WHERE id = ?", (ne, uid))
        else:
            remap[uid] = canonical[ne]
    for old_id, new_id in remap.items():
        cur.execute("UPDATE orders SET user_id = ? WHERE user_id = ?", (new_id, old_id))
    for old_id in remap:
        cur.execute("DELETE FROM users WHERE id = ?", (old_id,))
    for oid, dt in cur.execute("SELECT id, created_at FROM orders").fetchall():
        cur.execute("UPDATE orders SET created_at = ? WHERE id = ?", (norm_date(dt), oid))
    conn.commit()
    conn.close()


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "/app/users.db")
PY
python3 /app/dedup.py /app/users.db
"""
    write_lf(tdir / "solution/solve.sh", solve_sh)

    test_code = '''import re
import shutil
import sqlite3
import subprocess


def _q(db, sql):
    c = sqlite3.connect(db)
    r = c.execute(sql).fetchall()
    c.close()
    return r


def test_users_deduped_and_normalized():
    rows = _q("/app/users.db", "SELECT id, email FROM users ORDER BY id")
    assert rows == [(1, "alice@example.com"), (2, "bob@example.com"), (6, "carol@corp.io")]


def test_orders_reassigned():
    by_id = dict(_q("/app/users.db", "SELECT id, user_id FROM orders ORDER BY id"))
    assert by_id == {10: 1, 11: 1, 12: 1, 13: 2, 14: 2, 15: 6}


def test_dates_iso():
    dates = dict(_q("/app/users.db", "SELECT id, created_at FROM orders ORDER BY id"))
    assert dates == {
        10: "2025-01-05",
        11: "2025-01-06",
        12: "2025-01-07",
        13: "2025-02-14",
        14: "2025-02-15",
        15: "2025-03-09",
    }


def test_no_orphan_orders():
    rem = _q("/app/users.db", "SELECT id FROM orders WHERE user_id NOT IN (SELECT id FROM users)")
    assert rem == []


def test_amount_conservation():
    s1 = _q("/app/users.db.bak", "SELECT SUM(amount) FROM orders")[0][0]
    s2 = _q("/app/users.db", "SELECT SUM(amount) FROM orders")[0][0]
    assert s1 == s2 == 2100


def test_idempotent(tmp_path):
    tmp_db = tmp_path / "copy.db"
    shutil.copyfile("/app/users.db.bak", tmp_db)
    assert subprocess.run(["python3", "/app/dedup.py", str(tmp_db)]).returncode == 0
    assert subprocess.run(["python3", "/app/dedup.py", str(tmp_db)]).returncode == 0
    assert _q(str(tmp_db), "SELECT * FROM users ORDER BY id") == _q("/app/users.db", "SELECT * FROM users ORDER BY id")
    assert _q(str(tmp_db), "SELECT * FROM orders ORDER BY id") == _q("/app/users.db", "SELECT * FROM orders ORDER BY id")
'''
    write_lf(tdir / "tests/test_outputs.py", test_code)


def main():
    TASKS_DIR.mkdir(parents=True, exist_ok=True)
    copy_existing("interval_ledger_bugfix")
    copy_existing("mini_http_router_fix")
    build_rate_limiter_bugfix()
    build_config_merge_bugfix()
    build_markdown_toc_bugfix()
    build_csv_cleaner_cli()
    build_json_log_stats()
    build_sqlite_dedup_cli()
    print("Built all 8 v2 tasks under", TASKS_DIR)


if __name__ == "__main__":
    main()
