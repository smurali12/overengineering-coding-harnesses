"""Run the eight-task extension after the three initial samples are complete."""

from argparse import Namespace
import sys
import time

import aggregate
import run
from terra_luna import matched_tasks

MODELS = ["gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna"]
EXTRA = [
    "wal-recovery-ordering", "cargo-flight-dispatch", "data-anonymization",
    "heat-pump-warranty", "intrastat-meldung", "ontology-kg-querying",
    "payments-pipeline-fix", "production-planning",
]


def main():
    if sys.argv[1:] not in (["plan"], ["go"]):
        raise SystemExit("Usage: matched16.py plan|go")
    command = sys.argv[1]
    run.MODELS["codex"] = MODELS
    initial = run.build_queue(["codex"], matched_tasks(), 1)
    extra = run.build_queue(["codex"], EXTRA, 1)
    assert len(set(initial + extra)) == 96
    sys.argv = ["run.py", command, "--harness", "codex", "--tasks", ",".join(EXTRA),
                "--wait", "--start-max", "100", "--par", "3", "--codex-par", "3"]
    if command == "go":
        rows = [run.audit.inspect_cell(str(run.JOBS), c) for c in initial + extra]
        if any(r["status"] not in run.VALID for r in rows[:len(initial)]):
            raise SystemExit("Initial eight-task sample incomplete")
        run.ARGS = Namespace(start_max=100)
        until = max(run.codex_pause_until(r) for r in rows if r["status"] in run.VALID)
        while time.time() < until and not run.STOP.exists():
            time.sleep(min(30, max(0, until - time.time())))
    run.main()
    if command == "go":
        sys.argv = ["aggregate.py"]
        aggregate.main()
        if any(run.Runner.status(c) not in run.VALID for c in extra):
            raise SystemExit("Incomplete extension. See logs/runner.log")


if __name__ == "__main__":
    main()
