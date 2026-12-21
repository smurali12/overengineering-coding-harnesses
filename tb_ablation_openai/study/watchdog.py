"""Launch the runner as a child and report exit without a terminal event."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import uuid

from .notify import notify


def unexpected_exit(marker, code, run_name):
    try:
        state = json.loads(marker.read_text())
        status = state.get("event")
    except (OSError, ValueError, AttributeError):
        status = None
        state = {}
    if status in {"paused", "completed"}:
        return False
    details = " | ".join(f"{key}={state[key]}" for key in (
        "model", "task", "configuration", "attempt", "completed", "total",
    ) if key in state)
    notify("ResearchEval exited unexpectedly", f"{run_name} | runner exit {code} | {details}")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("runner_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    forwarded = args.runner_args
    if forwarded[:1] == ["--"]:
        forwarded = forwarded[1:]
    marker = args.out.resolve() / "lifecycle" / f"{uuid.uuid4().hex}.json"
    env = dict(os.environ, STUDY_LIFECYCLE_MARKER=str(marker))
    command = [sys.executable, "-m", "study.runner", *forwarded, "--out", str(args.out)]
    try:
        with subprocess.Popen(command, env=env, start_new_session=True) as process:
            try:
                code = process.wait()
            except KeyboardInterrupt:
                process.send_signal(signal.SIGINT)
                code = process.wait()
    except OSError:
        code = 1
    missing = unexpected_exit(marker, code, args.out.name)
    return code if code > 0 else (1 if missing else 0)


if __name__ == "__main__":
    raise SystemExit(main())
