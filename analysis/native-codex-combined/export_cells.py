"""Export the Astra/Terra/Luna cells from a tb_native jobs folder to data/astra_terra_luna_cells.csv.

    tb_native/.venv/bin/python -B analysis/native-codex-combined/export_cells.py [JOBS_DIR]

JOBS_DIR defaults to tb_native/jobs. Only four-field cell IDs (codex__model__preset__task) are read;
these all ran at high reasoning effort, which is checked against each job's config.json. Account
rate-limit telemetry is not written, and usage-limit messages are cut to their first sentence.
"""

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tb_native"))
import audit  # noqa: E402

KEEP = [
    "cell", "trial", "model", "effort", "task", "preset", "rep", "status", "reason", "reward", "tests_passed",
    "tests_total", "frac", "wall_min", "in_tok", "cache_tok", "out_tok", "reasoning_tok", "tool_calls",
    "subagent_calls", "tool_counts", "cli_version", "exception",
]  # fmt: skip


def main():
    jobs = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "tb_native/jobs"
    names = sorted(n.name for n in jobs.iterdir() if n.is_dir() and n.name.count("__") == 3)
    rows = []
    for name in names:
        effort = json.loads((jobs / name / "config.json").read_text())
        effort = json.dumps(effort)
        assert '"reasoning_effort": "high"' in effort, f"{name}: expected high effort"
        r = audit.inspect_cell(str(jobs), name)
        r["effort"] = "high"
        if r["status"] != "ok" and r.get("reason"):
            r["reason"] = str(r["reason"]).split(".")[0][:60]
        rows.append(r)
    out = HERE / "data/astra_terra_luna_cells.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=KEEP, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} cells -> {out}")


if __name__ == "__main__":
    main()
