"""Experiment 7: fill holes in the full-vs-bare data before a 5-hour usage reset.

  a  missing partners and errored cells: `bare` for every sweep task that only had `full`, plus
     cells whose first attempt ended in a harness/build error
  b  repeats (full_r2 / bare_r2, then _r3) on the tasks whose scores vary between runs. Both arms
     of a pair are queued next to each other, so they run at the same time under the same load.

Cells only start if their expected duration fits before the deadline. At the deadline, or at
KILL_AT % of the session, this runner stops only the processes and containers it started. Cells
that did not finish are removed, and an earlier committed attempt is restored from git.

Log: logs/runners/exp7_hole_fill.log.
Usage: DEADLINE="YYYY-mm-dd HH:MM" PAR=12 python3 experiments/exp7_hole_fill.py [--dry]
SKIP="cell cell ..." leaves out cells that another instance is running.
START_MAX, KILL_AT and RESERVE set the session limits, WEEK_MAX the weekly one (default 85),
HEAVY_MAX the CPU-heavy cells at once.
PAR is re-read from state/exp7_par.txt if that file exists, so it can be changed while running.
"""

import asyncio
import datetime
import os
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import orchestrate as O  # noqa: E402

H4, H5, S5, O4, O5 = "haiku-4-5", "haiku-5-5", "sonnet-5-5", "opus-4-5", "opus-5-5"
NEW = [O5, S5, H5]
# Session % limits. A cell starts only if the session plus RESERVE % for every running cell (and the
# new one) stays within START_MAX, so runs in progress can finish before KILL_AT.
START_MAX = float(os.environ.get("START_MAX", "90"))
KILL_AT = float(os.environ.get("KILL_AT", "97"))
RESERVE = float(os.environ.get("RESERVE", "0"))
WEEK_MAX = float(os.environ.get("WEEK_MAX", "85"))
POLL = 20  # seconds between usage checks
# Tasks with CPU-heavy verifiers; too many at once distorts timing tests and verifier timeouts.
HEAVY = {"nextjs-performance", "mvcc-lsm-compaction", "react-lead-form", "sglang-qwen-burst",
         "sound-change-cascade"}  # fmt: skip
HEAVY_MAX = int(os.environ.get("HEAVY_MAX", "99"))
PAR_FILE = os.path.join(O.STATE_DIR, "exp7_par.txt")

# expected minutes per cell including image build and verifier (from earlier runs, upper side)
EST = {
    "sound-change-cascade": 29, "fin-saccr-rwa": 20, "hof-topology-interpenetration": 19,
    "react-lead-form": 14, "sglang-qwen-burst": 12, "nextjs-performance": 12,
    "embedding-drift-monitor": 13, "cargo-flight-dispatch": 10, "session-window-debug": 6,
    "bun-sourcemap-leak": 6, "mvcc-lsm-compaction": 5, "wal-recovery-ordering": 6,
}  # fmt: skip


def build_queue():
    hof, fin, snd = "hof-topology-interpenetration", "fin-saccr-rwa", "sound-change-cascade"
    q = [(m, "bare", snd) for m in (O5, S5, H5)]
    q += [(O5, "full", hof), (O5, "bare", hof), (S5, "full", hof), (S5, "bare", hof)]
    q += [(H5, "bare", hof), (H5, "full", fin)]
    q += [(m, "bare", fin) for m in NEW]
    for t in ("react-lead-form", "nextjs-performance", "cargo-flight-dispatch",
              "mvcc-lsm-compaction", "sglang-qwen-burst"):  # fmt: skip
        q += [(m, "bare", t) for m in NEW]
    q.append((S5, "full", "nextjs-performance"))
    vary = ["session-window-debug", "bun-sourcemap-leak", "mvcc-lsm-compaction",
            "cargo-flight-dispatch"]  # fmt: skip
    q += [(m, c, t) for t in vary for m in NEW for c in ("full_r2", "bare_r2")]
    for t in (fin, "react-lead-form", "sglang-qwen-burst", "nextjs-performance"):
        q += [(O4, "bare", t), (H4, "bare", t)]
    q += [(m, c, t) for t in vary for m in NEW for c in ("full_r3", "bare_r3")]
    q += [(H4, "bare", t) for t in ("session-window-debug", "mvcc-lsm-compaction",
                                    "cargo-flight-dispatch")]  # fmt: skip
    # first repeats of the remaining tasks whose scores differ between models or configs
    q += [(m, c, hof) for m in (O5, S5, H5) for c in ("full_r2", "bare_r2")]
    q += [(m, c, snd) for m in (S5, O5, H5) for c in ("full_r2", "bare_r2")]
    q += [(m, c, fin) for m in (O5, S5) for c in ("full_r2", "bare_r2")]
    # remaining Opus 4.5 / Haiku 4.5 partners, then more repeats
    q += [(O4, "full", hof)] + [(m, "bare", t) for t in (hof, snd) for m in (O4, H4)]
    q += [(m, c, t) for t in ("embedding-drift-monitor", "wal-recovery-ordering")
          for m in NEW for c in ("full_r2", "bare_r2")]  # fmt: skip
    q += [(m, c, hof) for m in NEW for c in ("full_r3", "bare_r3")]
    q += [(m, c, fin) for m in (O5, S5) for c in ("full_r3", "bare_r3")]
    q += [(O4, c, t) for t in vary for c in ("full_r2", "bare_r2")]
    q.sort(key=lambda c: c[1] not in ("full", "bare"))  # first-round cells before repeats (stable)
    # cells already running under another instance of this runner
    seen = set(os.environ.get("SKIP", "").split())
    q = [c for c in q if O.cell_name(*c) not in seen]
    return O.pending(list(dict.fromkeys(q)))


def fits_load(task, running):
    """False if starting this task would put too many CPU-heavy cells on the VM."""
    tasks = [n.split("__")[2] for n in running]
    if HEAVY_MAX < 99 and task == "nextjs-performance" and task in tasks:
        return False
    return task not in HEAVY or sum(t in HEAVY for t in tasks) < HEAVY_MAX


def par():
    try:
        with open(PAR_FILE) as f:
            return int(f.read())
    except (OSError, ValueError):
        return int(os.environ.get("PAR", "12"))


def containers(name):
    """Containers of one cell's trial (compose projects are named after the trial folder)."""
    jd = os.path.join(O.ROOT, "jobs", name)
    trials = [d.lower() for d in os.listdir(jd) if "__" in d] if os.path.isdir(jd) else []
    out = subprocess.run(
        ["docker", "ps", "-a", "--format", "{{.ID}} {{.Names}}"], capture_output=True, text=True
    ).stdout
    rows = [line.split(None, 1) for line in out.splitlines()]
    return [i for i, n in rows if any(n.lower().startswith(t) for t in trials)]


async def run_cell(cell, procs):
    """orchestrate.run_cell, but in its own process group so it can be stopped on its own."""
    m, c, t = cell
    name = O.cell_name(*cell)
    jd = os.path.join(O.ROOT, "jobs", name)
    if os.path.exists(jd):
        shutil.rmtree(jd)
    os.makedirs(O.EMPTY, exist_ok=True)
    args = [
        O.HARBOR, "run", "-p", os.path.join(O.TASKS_DIR, t), "-a", "ablation_agent:AblationAgent",
        "--ak", f"model=claude-{m}", "--cpus", "ignore", "--memory", "ignore",
        "-o", os.path.join(O.ROOT, "jobs"), "--job-name", name,
    ]  # fmt: skip
    for kv in O.CONFIGS[c]:
        args += ["--ak", kv]
    env = O.no_api_env(HARBOR_TELEMETRY="0", PYTHONPATH=O.ROOT)
    with open(os.path.join(O.ROOT, "logs", name + ".log"), "w") as lf:
        p = await asyncio.create_subprocess_exec(
            *args, stdout=lf, stderr=subprocess.STDOUT, cwd=O.ROOT, env=env, start_new_session=True
        )
        procs[name] = p
        await p.wait()
    return O.cell_outcome(name)


async def stop_running(procs, running):
    names = sorted(running)
    O.log(f"exp7: stopping unfinished: {names}")
    for sig, wait in ((signal.SIGINT, 25), (signal.SIGKILL, 2)):
        for n in names:
            if n in procs and procs[n].returncode is None:
                try:
                    os.killpg(procs[n].pid, sig)
                except ProcessLookupError:
                    pass
        end = time.time() + wait
        while time.time() < end and any(procs[n].returncode is None for n in names if n in procs):
            await asyncio.sleep(1)
    for n in names:
        ids = containers(n)
        if ids:
            subprocess.run(["docker", "rm", "-f", *ids], capture_output=True)
        paths = [os.path.join(O.ROOT, "jobs", n), os.path.join(O.ROOT, "logs", n + ".log")]
        shutil.rmtree(paths[0], ignore_errors=True)
        if os.path.exists(paths[1]):
            os.remove(paths[1])
        for p in paths:  # put back an earlier committed attempt, if there was one
            subprocess.run(["git", "checkout", "-q", "--", p], cwd=O.ROOT, capture_output=True)


async def main():
    deadline = datetime.datetime.strptime(os.environ["DEADLINE"], "%Y-%m-%d %H:%M").timestamp()
    queue = build_queue()
    O.log(f"exp7: {len(queue)} cells, PAR={par()}, deadline {time.ctime(deadline)}")
    if "--dry" in sys.argv:
        print("\n".join(O.cell_name(*c) for c in queue))
        return
    running, procs, recent = {}, {}, []
    s = w = 0
    last, last_ok = 0.0, time.time()

    async def worker(cell):
        name, t0 = O.cell_name(*cell), time.time()
        out = await run_cell(cell, procs)
        O.log(f"exp7 finished {name}: {out} in {(time.time() - t0) / 60:.1f} min")
        recent.append(out)
        running.pop(name, None)

    launching = True
    while running or (queue and launching):
        now = time.time()
        if now >= deadline:
            O.log("exp7: deadline")
            break
        if now - last >= POLL:
            last = now
            try:
                s, w = await asyncio.to_thread(O.usage)
                last_ok = time.time()
                O.log(f"exp7: usage session {s}% week {w}%; {len(running)} running, "
                      f"{len(queue)} queued")  # fmt: skip
            except Exception as e:
                O.log(f"exp7: usage check failed: {e}")
        if now - last_ok > 300:
            O.log("exp7: no usage reading for 5 min; stopping to be safe")
            break
        if s >= KILL_AT or w >= WEEK_MAX + 3:
            O.log(f"exp7: usage guard hit (session {s}%, week {w}%)")
            break
        if launching and len(recent) >= 6 and sum(o != "ok" for o in recent[-6:]) >= 4:
            O.log(f"exp7: too many failures {recent[-6:]}; no new runs")
            launching = False
        room = s < START_MAX and s + RESERVE * (len(running) + 1) <= START_MAX
        if launching and not running and not room:
            O.log(f"exp7: session {s}%: no room for another cell")
            break
        if launching and len(running) < par() and room and w < WEEK_MAX and now - last_ok < 90:
            i = next((i for i, c in enumerate(queue)
                      if now + EST[c[2]] * 60 < deadline and fits_load(c[2], running)),
                     None)  # fmt: skip
            if i is None and running and any(now + EST[c[2]] * 60 < deadline for c in queue):
                pass  # only heavy cells are left; wait for a heavy slot
            elif i is not None:
                cell = queue.pop(i)
                name = O.cell_name(*cell)
                running[name] = asyncio.create_task(worker(cell))
                O.log(f"exp7 start {name}")
                await asyncio.sleep(3)
                continue
            else:
                launching = False
                O.log("exp7: nothing else fits before the deadline")
        await asyncio.sleep(3)
    if running:
        await stop_running(procs, running)
    O.log(f"exp7: done; not run: {[O.cell_name(*c) for c in queue]}")


if __name__ == "__main__":
    asyncio.run(main())
