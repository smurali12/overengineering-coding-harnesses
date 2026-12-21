"""Run eight additional paired tasks per model after matched16.py finishes."""

import json
import os
import subprocess
import sys
import time
from threading import Timer

import aggregate
import run
from matched16 import EXTRA, MODELS, matched_tasks

HARD = [
    "biped-contact-dynamics", "freight-dispatch-shift", "retro-console-soc",
    "layout-config-recreation", "telecom-entity-resolution", "satb-audio-transcription",
    "lake-temp-glm", "vf2-speedup-networkx",
]


def live_reset():
    """Use the benchmark login's own five-hour and weekly windows."""
    cli = run.ROOT / ".local/codex/node_modules/.bin/codex"
    env = dict(os.environ, CODEX_HOME=str(run.CODEX_AUTH.parent))
    requests = [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "usage", "version": "1"}}},
        {"id": 2, "method": "account/rateLimits/read", "params": {}},
    ]
    with subprocess.Popen([cli, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, env=env) as proc:
        timer = Timer(20, proc.kill)
        timer.start()
        try:
            for q in requests:
                print(json.dumps(q), file=proc.stdin, flush=True)
                result = next(x["result"] for x in map(json.loads, proc.stdout) if x.get("id") == q["id"])
        finally:
            timer.cancel()
            proc.terminate()
    limits = (result.get("rateLimitsByLimitId") or {}).get("codex") or result["rateLimits"]
    return max((w["resetsAt"] for w in (limits.get("primary"), limits.get("secondary"))
                if w and w.get("usedPercent", 0) >= 100 and w.get("resetsAt")), default=0)


def pause(row):
    fallback = original_pause(row)
    if row.get("status") == "limit":
        try:
            return live_reset() or fallback
        except Exception as exc:
            run.log(f"Usage check unavailable ({type(exc).__name__}), using log reset")
    return fallback


original_pause = run.codex_pause_until


def main():
    if sys.argv[1:] not in (["plan"], ["go"]):
        raise SystemExit("Usage: hard8.py plan|go")
    command = sys.argv[1]
    run.MODELS["codex"] = MODELS
    initial = run.build_queue(["codex"], matched_tasks() + EXTRA, 1)
    if command == "go":
        rows = [run.audit.inspect_cell(str(run.JOBS), c) for c in initial]
        if any(r["status"] not in run.VALID or not r.get("tests_total") for r in rows):
            raise SystemExit("Verify the initial 96 scores first")
        run.codex_pause_until = pause
    for model in MODELS:
        run.MODELS["codex"] = [model]
        if command == "go":
            if run.STOP.exists():
                break
            try:
                until = live_reset()
                if until > time.time():
                    run.log(f"Waiting for reset at {time.ctime(until)}")
                while time.time() < until and not run.STOP.exists():
                    time.sleep(min(30, max(0, until - time.time())))
            except Exception as exc:
                run.log(f"Usage check unavailable ({type(exc).__name__}), using runner guard")
        sys.argv = ["run.py", command, "--harness", "codex", "--tasks", ",".join(HARD),
                    "--par", "3", "--codex-par", "3", "--wait", "--start-max", "100"]
        run.main()
        if command == "go":
            sys.argv = ["aggregate.py"]
            aggregate.main()
            cells = run.build_queue(["codex"], HARD, 1)
            if any(run.Runner.status(c) not in run.VALID for c in cells):
                raise SystemExit(f"Incomplete hard tasks for {model}")


if __name__ == "__main__":
    main()
