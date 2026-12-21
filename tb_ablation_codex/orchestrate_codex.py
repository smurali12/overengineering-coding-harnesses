"""Run one smoke cell, then matched pairs. STOP pauses only this queue."""

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import aggregate_codex as report
from aggregate_codex import BASE, MODEL, ROOT, SMOKE, export, inspect_cell, save, valid

sys.path.insert(0, str(ROOT.parent))
from tb_ablation.orchestrate import CONFIGS, eligible_tasks

sys.path.insert(0, str(ROOT.parent / "tb_ablation_gemini"))
from run_carbon_48 import get_matched_hn_tasks


def reset_time(message, now):
    """Codex renders try-again times in the local timezone."""
    cleaned = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", message, flags=re.I)
    match = re.search(r"([A-Za-z]+ \d{1,2}, \d{4}) (?:at )?(\d{1,2}:\d{2} [AP]M)", cleaned, re.I)
    if match:
        for fmt in ("%b", "%B"):
            try:
                ts = datetime.strptime(
                    " ".join(match.groups()), fmt + " %d, %Y %I:%M %p"
                ).timestamp()
                if ts > now:
                    return ts
            except ValueError:
                continue
    # Some rate-limit messages omit a timestamp. Retry a single cell first.
    return now + 60


def queue():
    eligible = set(eligible_tasks()) - {"atrx-vep-crispr"}
    matched = [t for t in get_matched_hn_tasks() if t in eligible]
    tasks = matched + sorted(eligible.difference(matched))
    return [f"{MODEL}__{c}__{t}" for t in tasks for c in ("full", "bare")]


def launch(name):
    model, config, task = name.split("__")
    job = ROOT / "jobs" / name
    log = ROOT / "logs" / (name + ".log")
    if job.exists():
        archive = ROOT / "archive" / str(time.time_ns())
        archive.mkdir(parents=True)
        job.rename(archive / name)
        if log.exists():
            log.rename(archive / log.name)
    args = [
        os.environ["HARBOR"],
        "run",
        "-p",
        str(Path(os.environ["TASKS_DIR"]) / task),
        "-a",
        "codex_ablation_agent:CodexAblationAgent",
        "--ak",
        "model=" + model,
        "--cpus",
        "ignore",
        "--memory",
        "ignore",
        "-o",
        str(ROOT / "jobs"),
        "--job-name",
        name,
    ]
    for option in CONFIGS[config]:
        args.extend(["--ak", option])
    print(time.ctime(), "starting", name)
    with log.open("w") as f:
        return subprocess.Popen(
            args, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, start_new_session=True
        )


def run_round(number):
    for d in ("jobs", "logs"):
        (ROOT / d).mkdir(exist_ok=True)
    names = queue()
    pending = deque(n for n in names if not valid(inspect_cell(n)))
    active, attempts = {}, {}
    workers = max(1, int(os.getenv("PAR", "4")))
    stop = BASE / "STOP"
    running = "Running full and bare trials"
    phase = running
    resume_at = 0
    probe = False
    previous = ROOT / "orch_state.json"
    if previous.exists():
        resume_at = report.read(previous).get("resume_at", 0)
    smoke_ok = valid(inspect_cell(SMOKE)) or number > 1

    def refresh():
        state = dict(
            phase=f"Round {number} · " + (phase if smoke_ok else "Smoke test · " + phase),
            active=list(active),
            pending=list(pending),
            attempts=attempts,
            pid=os.getpid(),
            updated=time.time(),
            resume_at=resume_at,
        )
        save("orch_state.json", json.dumps(state, indent=2))
        export(state)

    def interrupt(*_):
        stop.touch()

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    try:
        while active or pending:
            if stop.exists():
                phase = "Stopped by request"
                break
            for name, proc in list(active.items()):
                if proc.poll() is None:
                    continue
                del active[name]
                row = inspect_cell(name) or {}
                print(time.ctime(), name, row)
                if "quota:" in row.get("error", "").lower():
                    resume_at = max(resume_at, reset_time(row["error"], time.time()))
                    print(time.ctime(), "Automatic retry at", time.ctime(resume_at))
                    pending.appendleft(name)
                    attempts[name] -= 1
                    continue
                if name == SMOKE and number == 1:
                    if not valid(row):
                        phase = "Smoke test failed"
                        return
                    smoke_ok = True
                if not valid(row) and row.get("stop") != "wall_clock" and attempts[name] < 2:
                    pending.append(name)
            if resume_at > time.time():
                phase = "Subscription limit · automatic resume at " + time.ctime(resume_at)
                refresh()
                time.sleep(min(10, max(0, resume_at - time.time())))
                continue
            if resume_at:
                resume_at = 0
                phase = running
                probe = not active
            if probe and active:
                probe = not any(
                    any((ROOT / "jobs" / n).glob("*__*/agent/usage.jsonl")) for n in active
                )
            while pending and len(active) < (workers if smoke_ok and not probe else 1):
                name = pending.popleft()
                attempts[name] = attempts.get(name, 0) + 1
                active[name] = launch(name)
            refresh()
            if active:
                time.sleep(10)
        else:
            phase = "Queue complete"
    finally:
        for p in active.values():
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGINT)
        for p in active.values():
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
        active.clear()
        refresh()
        print(time.ctime(), phase)
    return phase == "Queue complete"


def main():
    global ROOT
    with (BASE / "runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        number = 1
        while not (BASE / "STOP").exists():
            ROOT = report.ROOT = BASE if number == 1 else BASE / "repeats" / f"round-{number:03d}"
            ROOT.mkdir(parents=True, exist_ok=True)
            state = ROOT / "orch_state.json"
            if state.exists() and report.read(state)["phase"].endswith("Queue complete"):
                number += 1
                continue
            if not run_round(number) or os.getenv("CONTINUOUS") != "1":
                break
            number += 1


if __name__ == "__main__":
    main()
