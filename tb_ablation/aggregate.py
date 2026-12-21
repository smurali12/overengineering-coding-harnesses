"""Summarize jobs/<model>__<config>__<task>/ into results.csv and a table on stdout.

Rows are tagged with the experiment that produced them and sorted by experiment, task, model
and config. Pass --pivot for pass rate / mean test fraction per model x config.
"""

import csv
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from orchestrate import MODELS, PILOT  # noqa: E402

CONFIG_ORDER = [
    "full", "no_plan", "no_tips", "no_truncate", "no_verify", "bare", "full_r2", "bare_r2", "full_r3", "bare_r3",
    "full_long", "bare_long", "none", "short", "lean",
]  # fmt: skip
EXPERIMENTS = [
    "1_pilot_grid", "2_opus_grid", "3_sweep", "4a_full_vs_bare", "4b_opus_full_vs_bare",
    "5_biped_long", "6_minimal_harness", "7_hole_fill",
]  # fmt: skip


def index(seq, x):
    return seq.index(x) if x in seq else len(seq)


def started_by_opus_runner():
    p = os.path.join(ROOT, "logs", "runners", "exp4b_opus_full_vs_bare.log")
    if not os.path.exists(p):
        return set()
    with open(p) as f:
        return set(re.findall(r"opus start (\S+)", f.read()))


def started_by_hole_fill():
    cells = set()
    for p in glob.glob(os.path.join(ROOT, "logs", "runners", "exp7_hole_fill*.log")):
        with open(p) as f:
            cells |= set(re.findall(r"exp7 finished (\S+): (?:ok|harness_error)", f.read()))
    return cells


def experiment(model, cfg, task, opus_cells, hole_cells=()):
    if f"{model}__{cfg}__{task}" in hole_cells:
        return "7_hole_fill"
    if cfg in ("none", "short", "lean"):
        return "6_minimal_harness"
    if cfg.endswith("_long"):
        return "5_biped_long"
    if cfg.endswith("_r2") or f"{model}__{cfg}__{task}" in opus_cells:
        return "4b_opus_full_vs_bare"
    if task in PILOT:
        if model.startswith("opus"):
            return "2_opus_grid"
        if model in ("haiku-5-5", "sonnet-5-5"):
            return "1_pilot_grid"
        return "3_sweep"  # haiku-4-5 / sonnet-4-6 full, completing the sweep row
    return "4a_full_vs_bare" if cfg == "bare" else "3_sweep"


def collect():
    opus_cells = started_by_opus_runner()
    hole_cells = started_by_hole_fill()
    rows = []
    for jobdir in sorted(glob.glob(os.path.join(ROOT, "jobs", "*__*__*"))):
        model, cfg, task = os.path.basename(jobdir).split("__")
        trials = [d for d in glob.glob(os.path.join(jobdir, "*__*")) if os.path.isdir(d)]
        if not trials:
            continue
        t = trials[0]
        r = {
            "experiment": experiment(model, cfg, task, opus_cells, hole_cells),
            "model": model, "config": cfg, "task": task, "reward": None, "tests": "",
            "frac": None, "turns": None, "stop": "", "wall_min": None, "out_tok": None,
            "in_tok": None, "error": "",
        }  # fmt: skip
        try:
            with open(os.path.join(t, "result.json")) as f:
                res = json.load(f)
            vr = res.get("verifier_result") or {}
            r["reward"] = (vr.get("rewards") or {}).get("reward")
            ex = res.get("exception_info")
            if ex:
                msg = (ex.get("exception_message") or "")[:80]
                r["error"] = (ex.get("exception_type") or "") + ": " + msg
        except Exception as e:
            r["error"] = f"no result ({e.__class__.__name__})"
        ctrf = os.path.join(t, "verifier", "ctrf.json")
        if os.path.exists(ctrf):
            with open(ctrf) as f:
                s = json.load(f)["results"]["summary"]
            r["tests"] = f"{s['passed']}/{s['tests']}"
            r["frac"] = round(s["passed"] / s["tests"], 3) if s["tests"] else None
        tj = os.path.join(t, "agent", "trajectory.json")
        if os.path.exists(tj):
            with open(tj) as f:
                sm = json.load(f)["summary"]
            u = sm["usage"]
            if sm.get("error"):
                r["error"] = "harness: " + sm["error"][:70]
            r.update(
                turns=sm["turns"],
                stop=sm["stop_reason"],
                wall_min=round(sm["wall_sec"] / 60, 1),
                out_tok=u["output"],
                in_tok=u["input"] + u["cache_read"] + u["cache_write"],
            )
        rows.append(r)
    rows.sort(
        key=lambda r: (
            index(EXPERIMENTS, r["experiment"]),
            r["task"],
            index(MODELS, r["model"]),
            index(CONFIG_ORDER, r["config"]),
        )
    )
    return rows


def fmt(v):
    return "-" if v is None else str(v)


def main():
    rows = collect()
    if not rows:
        sys.exit("no jobs found")
    with open(os.path.join(ROOT, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    show = ["experiment", "task", "model", "config", "reward", "tests", "turns", "stop",
            "wall_min", "in_tok", "out_tok", "error"]  # fmt: skip
    widths = {c: max(len(c), *(len(fmt(r[c])) for r in rows)) for c in show}
    print("  ".join(c.ljust(widths[c]) for c in show))
    for r in rows:
        print("  ".join(fmt(r[c]).ljust(widths[c]) for c in show))

    clean = [r for r in rows if r["reward"] is not None and not r["error"]]
    if "--pivot" in sys.argv and clean:
        print()
        cfgs = [c for c in CONFIG_ORDER if any(r["config"] == c for r in clean)]
        models = sorted({r["model"] for r in clean}, key=lambda m: index(MODELS, m))
        print("model".ljust(11) + "".join(c.ljust(18) for c in cfgs))
        for m in models:
            line = m.ljust(11)
            for c in cfgs:
                rs = [r for r in clean if r["model"] == m and r["config"] == c]
                if not rs:
                    line += "-".ljust(18)
                    continue
                pr = sum(r["reward"] >= 1 for r in rs) / len(rs)
                fr = [r["frac"] for r in rs if r["frac"] is not None]
                mean = sum(fr) / len(fr) if fr else float("nan")
                line += f"{pr:.2f}|{mean:.2f} n={len(rs)}".ljust(18)
            print(line)
        print("(cells: pass rate | mean fraction of tests passed, n = runs)")


if __name__ == "__main__":
    main()
