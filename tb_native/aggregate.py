"""Rebuild results.csv from jobs/ and print the paired full-vs-bare comparison.

    ../tb_native/.venv/bin/python aggregate.py [--include-timeouts]

results.csv has one row per cell (every status, so nothing silently disappears). The
comparison keeps a (harness, model, effort, task, rep) pair only when both presets have a valid cell;
by default "valid" is status ok, and --include-timeouts adds cells that hit the shared wall cap.
"""

import argparse
import csv
import os
from statistics import mean
from collections import defaultdict

import audit

ROOT = os.path.dirname(os.path.abspath(__file__))
JOBS = os.path.join(ROOT, "jobs")
FIELDS = [
    "harness", "model", "effort", "preset", "task", "rep", "status", "reason", "reward", "solved", "tests_passed",
    "tests_total", "frac", "wall_min", "in_tok", "cache_tok", "out_tok", "reasoning_tok", "cost_est_usd",
    "cli_version", "tool_calls", "subagent_calls", "tool_counts", "exception", "trial", "cell",
]  # fmt: skip


def collect():
    if not os.path.isdir(JOBS):
        return []
    rows = [audit.inspect_cell(JOBS, n) for n in sorted(os.listdir(JOBS)) if n.count("__") in (3, 4)]
    return sorted(rows, key=lambda r: (r["harness"], r["model"], r["task"], r["rep"], r["preset"]))


def tokens(r):
    if r.get("in_tok") is not None and r.get("out_tok") is not None:
        return r["in_tok"] + r["out_tok"]


def paired(rows, valid):
    by = defaultdict(dict)
    for r in rows:
        if r["status"] in valid:
            group = by[(r["harness"], r["model"], r.get("effort"), r["task"], r["rep"])]
            if r["preset"] in group:
                raise ValueError("duplicate observation")
            group[r["preset"]] = r
    return {k: v for k, v in by.items() if "full" in v and "bare" in v}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--include-timeouts", action="store_true")
    args = ap.parse_args()
    rows = collect()
    with open(os.path.join(ROOT, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    status = defaultdict(int)
    for r in rows:
        status[(r["harness"], r["status"])] += 1
    print(f"{len(rows)} cells in results.csv")
    for (h, s), n in sorted(status.items()):
        print(f"  {h:6} {s:18} {n}")

    valid = {"ok", "timeout"} if args.include_timeouts else {"ok"}
    pairs = paired(rows, valid)
    groups = defaultdict(list)
    for (h, m, e, _, _), v in pairs.items():
        groups[(h, m, e or "legacy")].append(v)
    for (h, m, e), ps in sorted(groups.items()):
        n = len(ps)
        print(f"\n{h} {m} {e}: {n} matched pairs")
        delta = [v["full"]["frac"] - v["bare"]["frac"] for v in ps
                 if v["full"]["frac"] is not None and v["bare"]["frac"] is not None]
        print(f"  full better {sum(d>0 for d in delta)}, bare better {sum(d<0 for d in delta)}, "
              f"tied {delta.count(0)}, unmeasured {n-len(delta)}")
        print(f"  full subagent calls {sum(v['full']['subagent_calls'] for v in ps)}")
        for label, fn in [("solved", lambda r: r.get("reward")), ("fraction", lambda r: r.get("frac")),
                          ("tokens", tokens), ("minutes", lambda r: r.get("wall_min"))]:
            complete = [(fn(v["full"]), fn(v["bare"])) for v in ps]
            complete = [(f, b) for f, b in complete if f is not None and b is not None]
            if not complete:
                print(f"  {label}: unknown")
                continue
            full, bare = map(mean, zip(*complete))
            print(f"  {label} ({len(complete)}/{n}): full {full:.4g} bare {bare:.4g}")
    if not pairs:
        print("\nno matched pairs yet")


if __name__ == "__main__":
    main()
