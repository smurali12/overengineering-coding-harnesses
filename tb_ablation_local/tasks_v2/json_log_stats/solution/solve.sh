#!/usr/bin/env bash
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
