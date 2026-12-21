"""Experiment 4a: full vs bare. Runs the `bare` config for every model on the Exp 3 sweep tasks
that already have `full` results for at least 4 models, fastest tasks first, until a launch
deadline; unfinished runs are killed at a later hard stop.

Log: logs/runners/exp4a_full_vs_bare.log.
Usage: python3 experiments/exp4a_full_vs_bare.py  (env: PAR, LAUNCH_DEADLINE=HH:MM, HARD_STOP=HH:MM)
"""

import asyncio
import csv
import datetime
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import orchestrate as O  # noqa: E402

PAR = int(os.environ.get("PAR", "4"))
LAUNCH_DEADLINE = os.environ.get("LAUNCH_DEADLINE", "15:08")
HARD_STOP = os.environ.get("HARD_STOP", "15:30")


def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime.datetime.now().replace(hour=h, minute=m, second=0, microsecond=0).timestamp()


def task_order():
    subprocess.run([sys.executable, "aggregate.py"], cwd=O.ROOT, capture_output=True)
    with open(os.path.join(O.ROOT, "results.csv")) as f:
        rows = [
            r
            for r in csv.DictReader(f)
            if r["config"] == "full" and not r["error"] and r["wall_min"]
        ]
    by = {}
    for r in rows:
        by.setdefault(r["task"], []).append(float(r["wall_min"]))
    ok = [(sum(v) / len(v), t) for t, v in by.items() if len(v) >= 4 and t not in O.PILOT]
    return [t for _, t in sorted(ok)]


async def main():
    deadline, hard = at(LAUNCH_DEADLINE), at(HARD_STOP)
    tasks = task_order()
    queue = O.pending([(m, "bare", t) for t in tasks for m in O.MODELS])
    O.log(
        f"fvb: {len(queue)} bare cells over {len(tasks)} tasks; order {tasks}; "
        f"launch deadline {LAUNCH_DEADLINE}, hard stop {HARD_STOP}, PAR={PAR}"
    )
    sem = asyncio.Semaphore(PAR)
    running = set()

    async def worker(cell):
        name = O.cell_name(*cell)
        try:
            t0 = time.time()
            out = await O.run_cell(*cell)
            O.log(f"fvb finished {name}: {out} in {(time.time() - t0) / 60:.1f} min")
        finally:
            running.discard(name)
            sem.release()

    tasks_ = set()
    for cell in queue:
        await sem.acquire()
        if time.time() >= deadline:
            sem.release()
            O.log("fvb: launch deadline reached; no new runs")
            break
        if not await O.probe(cell[0]):
            O.log(f"fvb: {cell[0]} limited; skipping {O.cell_name(*cell)}")
            sem.release()
            continue
        running.add(O.cell_name(*cell))
        O.log(f"fvb start {O.cell_name(*cell)} ({len(running)} running)")
        tk = asyncio.create_task(worker(cell))
        tasks_.add(tk)
        tk.add_done_callback(tasks_.discard)
        await asyncio.sleep(3)
    while running and time.time() < hard:
        await asyncio.sleep(15)
    O.kill_at_hard_stop(running, "fvb")
    O.log("fvb: done")


if __name__ == "__main__":
    asyncio.run(main())
