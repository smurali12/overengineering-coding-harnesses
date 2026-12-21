"""Run native full/bare on the prior matched Codex sample, Terra before Luna."""

import csv
import sys
import time
from collections import defaultdict

import aggregate
import run


def matched_tasks():
    valid = defaultdict(set)
    with (run.REPO / "analysis/tables/t09_astra_per_task.csv").open() as f:
        for row in csv.DictReader(f):
            if row["valid"] == "True":
                valid[row["task"]].add(row["config"])
    tasks = sorted(t for t, configs in valid.items() if configs == {"full", "bare"})
    if len(tasks) != 8:
        raise SystemExit("Expected eight matched Astra tasks")
    return tasks


def main():
    if sys.argv[1:] not in (["plan"], ["go"]):
        raise SystemExit("Usage: terra_luna.py plan|go")
    command = sys.argv[1]
    tasks = matched_tasks()
    for model in ("gpt-6.1-terra", "gpt-6-luna"):
        run.MODELS["codex"] = [model]
        sys.argv = ["run.py", command, "--harness", "codex", "--tasks", ",".join(tasks),
                    "--wait", "--start-max", "100"]
        run.main()
        if command == "plan":
            continue
        sys.argv = ["aggregate.py"]
        aggregate.main()
        cells = run.build_queue(["codex"], tasks, 1)
        rows = [run.audit.inspect_cell(str(run.JOBS), c) for c in cells]
        if run.STOP.exists() or any(r["status"] not in run.VALID for r in rows):
            raise SystemExit(f"Stopped before advancing past {model}. See logs/runner.log")
        if model == "gpt-6.1-terra":
            until = max(map(run.codex_pause_until, rows))
            while time.time() < until and not run.STOP.exists():
                time.sleep(min(30, max(0, until - time.time())))


if __name__ == "__main__":
    main()
