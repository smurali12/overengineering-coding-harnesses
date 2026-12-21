import json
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
