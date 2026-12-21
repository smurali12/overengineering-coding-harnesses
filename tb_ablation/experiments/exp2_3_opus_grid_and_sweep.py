"""Experiments 2 and 3: the Opus ablation grid, then the six-model sweep.

Phase A (Exp 2): opus-4-5 / opus-5-5 x the 6 ablation configs x the 2 pilot tasks, plus reruns
  of any Exp 1 pilot cell (haiku-5-5 / sonnet-5-5) that hit a harness error.
Phase B (Exp 3): the `full` config x all 6 models x every eligible TB 4.1 task, task-major,
  lighter task images first so more tasks complete early.

Cells that already finished cleanly are skipped; harness errors retry once. Before a cell starts
its model is probed, and a usage-limited model is backed off for LIMIT_BACKOFF seconds.
State: state/orch_state.json. Log: logs/runners/exp2_3_opus_grid_and_sweep.log.

Usage: python3 experiments/exp2_3_opus_grid_and_sweep.py  (env: PAR, TASKS_DIR, HARBOR)
"""

import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import orchestrate as O  # noqa: E402

PAR = int(os.environ.get("PAR", "3"))
LIMIT_BACKOFF = 600
MAX_ATTEMPTS = 2
ABLATIONS = ["full", "no_plan", "no_tips", "no_truncate", "no_verify", "bare"]
HEAVY_IMAGE = ["micromamba", "playwright", "vllm", "fedora", "temurin", "cuda"]


def build_queue():
    q = []
    for task in O.PILOT:  # Exp 2
        for m in ["opus-4-5", "opus-5-5"]:
            q += [(m, c, task) for c in ABLATIONS]
    for m in ["haiku-5-5", "sonnet-5-5"]:  # Exp 1 reruns, if a cell had a harness error
        for task in O.PILOT:
            q += [(m, c, task) for c in ABLATIONS]
    for m in ["haiku-4-5", "sonnet-4-6"]:  # complete the full-config row for the pilot tasks
        q += [(m, "full", task) for task in O.PILOT]

    def weight(t):
        p = os.path.join(O.TASKS_DIR, t, "environment", "Dockerfile")
        df = open(p).read() if os.path.exists(p) else ""
        return (any(k in df for k in HEAVY_IMAGE), len(df), t)

    tasks = [t for t in O.eligible_tasks() if t not in O.PILOT]
    for task in sorted(tasks, key=weight):  # Exp 3
        q += [(m, "full", task) for m in O.MODELS]
    return q


async def main():
    os.makedirs(O.EMPTY, exist_ok=True)
    st = O.load_state()
    queue = build_queue()
    pending = []
    for cell in queue:
        name = O.cell_name(*cell)
        out = O.cell_outcome(name)
        if out == "ok" or cell[2] in st["unbuildable"]:
            continue
        if out is not None and st["attempts"].get(name, 0) >= MAX_ATTEMPTS:
            continue
        pending.append(cell)
    O.log(f"queue: {len(pending)} cells pending (of {len(queue)} total)")
    limited_until = {}
    running = set()
    sem = asyncio.Semaphore(PAR)
    done_count = 0

    async def worker(cell):
        nonlocal done_count
        name = O.cell_name(*cell)
        try:
            st["attempts"][name] = st["attempts"].get(name, 0) + 1
            st["status"][name] = "running"
            O.save_state(st)
            t0 = time.time()
            out = await O.run_cell(*cell)
            st["status"][name] = out or "unfinished"
            O.log(
                f"finished {name}: {out} in {(time.time() - t0) / 60:.1f} min "
                f"(attempt {st['attempts'][name]})"
            )
            if out == "build_error":
                if cell[2] not in st["unbuildable"]:
                    st["unbuildable"].append(cell[2])
                O.log(f"task {cell[2]} marked unbuildable; skipping its other cells")
            elif (
                out in ("harness_error", "other_error", None)
                and st["attempts"][name] < MAX_ATTEMPTS
            ):
                pending.append(cell)
            O.save_state(st)
            done_count += 1
            if done_count % 6 == 0:
                O.disk_cleanup()
        finally:
            running.discard(name)
            sem.release()

    tasks = set()
    while pending or running:
        if not pending:
            await asyncio.sleep(30)
            continue
        await sem.acquire()
        for t in O.unbuildable():  # prebuild.py may add tasks while this runs
            if t not in st["unbuildable"]:
                st["unbuildable"].append(t)
                O.log(f"task {t} marked unbuildable by prebuild; skipping its cells")
        pending[:] = [x for x in pending if x[2] not in st["unbuildable"]]
        now = time.time()
        pick = next((i for i, c in enumerate(pending) if limited_until.get(c[0], 0) <= now), None)
        if pick is None:
            sem.release()
            if not pending:
                continue
            wait = max(30, min(limited_until.get(x[0], 0) for x in pending) - now)
            O.log(f"all pending models limited; sleeping {wait / 60:.0f} min")
            await asyncio.sleep(min(wait, LIMIT_BACKOFF))
            continue
        cell = pending.pop(pick)
        if not await O.probe(cell[0]):
            limited_until[cell[0]] = time.time() + LIMIT_BACKOFF
            pending.insert(0, cell)
            sem.release()
            continue
        name = O.cell_name(*cell)
        running.add(name)
        O.log(f"start {name} ({len(pending)} pending, {len(running)} running)")
        tk = asyncio.create_task(worker(cell))
        tasks.add(tk)
        tk.add_done_callback(tasks.discard)
        await asyncio.sleep(5)
    O.log("queue exhausted")


if __name__ == "__main__":
    asyncio.run(main())
