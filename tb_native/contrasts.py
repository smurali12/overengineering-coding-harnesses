"""Matched estimands from audited native cells only. No pooling across harnesses."""
import csv
from collections import defaultdict
from statistics import mean

from aggregate import FIELDS, paired, tokens

METRICS = ("reward", "frac", "tokens", "in_tok", "cache_tok", "out_tok",
           "reasoning_tok", "wall_min", "tool_calls", "subagent_calls")


def value(row, key):
    if key == "tokens":
        return tokens(row)
    if key == "frac":
        return row["tests_passed"] / row["tests_total"] if row.get("tests_total") else None
    return row.get(key)


def write(path, rows, fields=None):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields or list(rows[0]), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def report(rows, out):
    write(out / "observations.csv", rows, FIELDS)
    matched, effects = [], []
    for mode, valid in [("ok", {"ok"}), ("including_timeouts", {"ok", "timeout"})]:
        pairs = paired(rows, valid)
        for key in METRICS:
            groups = defaultdict(dict)
            for (_, model, effort, task, rep), pair in sorted(pairs.items()):
                f, b = (value(pair[k], key) for k in ("full", "bare"))
                diff = f-b if f is not None and b is not None else None
                matched.append(dict(mode=mode, model=model, effort=effort, task=task, rep=rep,
                                    metric=key, full=f, bare=b, full_minus_bare=diff))
                if diff is not None:
                    groups[model, effort][task, rep] = (f, b)
            for (model, effort), items in sorted(groups.items()):
                f, b = map(mean, zip(*items.values()))
                effects.append(dict(mode=mode, metric=key, model=model, effort=effort,
                                    n=len(items), full=f, bare=b, difference=f-b,
                                    bare_saving_ratio=(f-b)/f if key=="tokens" and f else None))
            def contrast(label, effort, a, b):
                common = a.keys() & b.keys()
                if common:
                    d = mean((a[k][0]-a[k][1])-(b[k][0]-b[k][1]) for k in sorted(common))
                    effects.append(dict(mode=mode, metric=key, model=label, effort=effort,
                                        n=len(common), full=None, bare=None, difference=d,
                                        bare_saving_ratio=None))
            for m in ("gpt-6.2-sol", "gpt-6-luna"):
                for hi, lo in (("medium","low"), ("high","low"), ("high","medium")):
                    contrast(m, hi+" minus "+lo, groups[m,hi], groups[m,lo])
            for e in ("low", "medium", "high"):
                contrast("Sol minus Luna", e, groups["gpt-6.2-sol",e], groups["gpt-6-luna",e])
    if matched:
        write(out / "paired.csv", matched)
    if effects:
        write(out / "effects.csv", effects)
        opencode_comparison(effects,out)
    return effects


def opencode_comparison(effects, out):
    """Separate estimates, different interventions and task sets. No pooled effect."""
    from pathlib import Path
    data = (Path(__file__).resolve().parents[1]/"tb_opencode/research"/
            "native-opencode-phase2-results/data/effects.csv")
    with data.open() as stream:
        historical = {(r["effort"],r["outcome"]):float(r["effect"]) for r in csv.DictReader(stream)
                      if r["model"]=="gpt-6.2-sol" and r["component"]=="ALL"}
    comparison = []
    for row in effects:
        if row["model"]!="gpt-6.2-sol" or row["metric"] not in ("reward","frac","tokens"):
            continue
        key = row["effort"], {"frac":"fraction"}.get(row["metric"],row["metric"])
        if key not in historical:
            continue
        delta, previous = row["difference"], historical[key]
        comparison.append(dict(mode=row["mode"], effort=key[0], outcome=key[1],
                               codex_tasks=row["n"], codex_full_minus_bare=delta,
                               opencode_tasks=3, opencode_native_minus_ALL=previous,
                               direction=("zero" if not delta or not previous else
                                          "same" if delta*previous>0 else "opposite")))
    if comparison:
        write(out/"opencode-descriptive.csv",comparison)
