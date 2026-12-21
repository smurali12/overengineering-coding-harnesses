"""Experiment 4b: overnight full vs bare for the Opus models.

Order: biped-contact-dynamics first (both Opus models x full/bare), then the sweep tasks
(discriminating ones first), then not-yet-run tasks, then second repeats (full_r2 / bare_r2)
of the discriminating tasks. Each task's full and bare cells are queued next to each other so
pairs complete together.

Deadlines are re-read every loop from state/opus_deadline.txt ("LAUNCH | HARD", each as
YYYY-mm-dd HH:MM), so they can be changed without restarting. On a usage limit the runner waits
and retries the same cell rather than skipping it.

Log: logs/runners/exp4b_opus_full_vs_bare.log.
Usage: python3 experiments/exp4b_opus_full_vs_bare.py  (env: PAR)
"""

import asyncio
import datetime
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import orchestrate as O  # noqa: E402

PAR = int(os.environ.get("PAR", "3"))
DEADLINE_FILE = os.path.join(O.STATE_DIR, "opus_deadline.txt")
MODELS = ["opus-5-5", "opus-4-5"]
HEAVY = {"biped-contact-dynamics": 2}  # max concurrent runs of these (4 CPU / 8 GB each)

FIRST = ["biped-contact-dynamics"]
DISCRIM = [
    "bun-sourcemap-leak", "cargo-flight-dispatch", "mvcc-lsm-compaction", "react-lead-form",
    "nextjs-performance", "sglang-qwen-burst", "fin-saccr-rwa", "sound-change-cascade",
]  # fmt: skip
REPEAT = [
    "biped-contact-dynamics", "bun-sourcemap-leak", "cargo-flight-dispatch", "mvcc-lsm-compaction",
    "react-lead-form", "session-window-debug", "embedding-drift-monitor",
]  # fmt: skip


def deadlines():
    with open(DEADLINE_FILE) as f:
        a, b = f.read().split("|")

    def parse(s):
        return datetime.datetime.strptime(s.strip(), "%Y-%m-%d %H:%M").timestamp()

    return parse(a), parse(b)


def build_queue():
    el = O.eligible_tasks()
    rest = [t for t in el if t not in FIRST + DISCRIM + O.PILOT]
    q = []
    for t in FIRST + DISCRIM + rest:
        if t in el:
            q += [(m, c, t) for m in MODELS for c in ("full", "bare")]
    for t in REPEAT:
        q += [(m, c, t) for m in MODELS for c in ("full_r2", "bare_r2")]
    return O.pending(q)


async def main():
    queue = build_queue()
    la, hs = deadlines()
    O.log(
        f"opus: {len(queue)} cells; first {[O.cell_name(*c) for c in queue[:6]]}; "
        f"launch until {time.ctime(la)}, hard stop {time.ctime(hs)}, PAR={PAR}"
    )
    running = {}  # name -> task

    async def worker(cell):
        name = O.cell_name(*cell)
        try:
            t0 = time.time()
            out = await O.run_cell(*cell)
            O.log(f"opus finished {name}: {out} in {(time.time() - t0) / 60:.1f} min")
        finally:
            running.pop(name, None)

    i = 0
    while i < len(queue):
        la, hs = deadlines()
        if time.time() >= la:
            O.log("opus: launch deadline reached; no new runs")
            break
        if len(running) >= PAR:
            await asyncio.sleep(10)
            continue
        cell = queue[i]
        cap = HEAVY.get(cell[2])
        if cap and sum(1 for n in running if n.endswith("__" + cell[2])) >= cap:
            # let a lighter later cell go ahead, if one exists
            j = next((k for k in range(i + 1, len(queue)) if queue[k][2] not in HEAVY), None)
            if j is None:
                await asyncio.sleep(10)
                continue
            queue.insert(i, queue.pop(j))
            cell = queue[i]
        if not await O.probe(cell[0]):
            O.log(f"opus: {cell[0]} limited; waiting 10 min before retrying {O.cell_name(*cell)}")
            await asyncio.sleep(600)
            continue
        O.disk_cleanup()
        name = O.cell_name(*cell)
        running[name] = asyncio.create_task(worker(cell))
        O.log(f"opus start {name} ({len(running)} running)")
        i += 1
        await asyncio.sleep(3)
    while running and time.time() < deadlines()[1]:
        await asyncio.sleep(15)
    O.kill_at_hard_stop(running, "opus")
    O.log("opus: done")


if __name__ == "__main__":
    asyncio.run(main())
