"""High-throughput orchestrator to run gemini-4-carbon-medium (full & bare, no
per-cell wall-clock limit) on the 48 matched Hydrogen/Neon tasks, maximizing
remaining weekly quota before the weekly reset and stopping cleanly at reset so
next week's fresh quota is untouched.
"""
import asyncio
import collections
import csv
import datetime
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from aggregate_gemini import write_progress_md

ROOT = os.path.dirname(os.path.abspath(__file__))
LOCAL_BIN = os.path.expanduser("~/.local/bin")
TASKS_DIR = os.environ.get("TASKS_DIR") or os.path.expanduser("~/terminal-bench/tasks")
HARBOR = os.environ.get("HARBOR") or shutil.which("harbor") or os.path.join(LOCAL_BIN, "harbor")
AGY_BIN = os.environ.get("AGY_BIN") or shutil.which("agy") or os.path.join(LOCAL_BIN, "agy")
PAR = int(os.environ.get("PAR", "8"))
WALL_SEC = os.environ.get("WALL_SEC", "86400")
STOP_WEEKLY_REMAINING = float(os.environ.get("STOP_WEEKLY_REMAINING", "0.005"))
DRAIN_BEFORE_RESET_SEC = int(os.environ.get("DRAIN_BEFORE_RESET_SEC", "900"))
LIMIT_BACKOFF = 300
MAX_ATTEMPTS = 2
STATE = os.path.join(ROOT, "carbon_orch_state.json")
EMPTY = os.path.join(ROOT, ".empty_cwd")

MODEL = "gemini-4-carbon"
MODEL_SLUG = "gemini-4-carbon-medium"
CONFIGS = {
    "full": [],
    "bare": ["plan=false", "tips=false", "verify=false"],
}
ACTIVE_CONFIGS = ["full", "bare"]
PILOT = ["session-window-debug", "embedding-drift-monitor"]

RECENT_LOGS = collections.deque(maxlen=15)
ACTIVE_PROCS: dict[str, asyncio.subprocess.Process] = {}


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    RECENT_LOGS.append(line)
    print(line, flush=True)


def parse_iso_utc(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.timestamp()
    except Exception:
        return None


def load_state():
    if os.path.exists(STATE):
        return json.load(open(STATE))
    return {"attempts": {}, "unbuildable": [], "status": {}, "stopped_for_quota": False}


def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATE)


def get_matched_hn_tasks() -> list[str]:
    """Return the exact tasks completed cleanly by both gemini-4-hydrogen and gemini-4-neon."""
    csv_path = os.path.join(ROOT, "results.csv")
    rows = list(csv.DictReader(open(csv_path)))
    h_tasks = {
        r["task"] for r in rows
        if r["model"] == "gemini-4-hydrogen" and r["reward"] and not r["error"]
    }
    n_tasks = {
        r["task"] for r in rows
        if r["model"] == "gemini-4-neon" and r["reward"] and not r["error"]
    }
    matched = sorted(h_tasks & n_tasks)

    def weight(t: str):
        df_path = os.path.join(TASKS_DIR, t, "environment", "Dockerfile")
        df = open(df_path).read() if os.path.exists(df_path) else ""
        heavy = any(k in df for k in ["micromamba", "playwright", "vllm", "fedora", "temurin", "cuda"])
        return (heavy, len(df), t)

    ordered = [t for t in PILOT if t in matched]
    rest = [t for t in matched if t not in PILOT]
    ordered.extend(sorted(rest, key=weight))
    return ordered


def cell_name(m: str, c: str, t: str) -> str:
    return f"{m}__{c}__{t}"


def cell_outcome(name: str):
    jd = os.path.join(ROOT, "jobs", name)
    jr = os.path.join(jd, "result.json")
    if not os.path.exists(jr):
        return None
    try:
        if not json.load(open(jr)).get("finished_at"):
            return None
    except Exception:
        return None
    trials = [d for d in glob.glob(os.path.join(jd, "*__*")) if os.path.isdir(d)]
    if not trials:
        return "other_error"
    try:
        res = json.load(open(os.path.join(trials[0], "result.json")))
    except Exception:
        return "other_error"
    ex = res.get("exception_info")
    if not ex:
        return "ok"
    etype = ex.get("exception_type") or ""
    emsg = ex.get("exception_message") or ""
    txt = f"{etype} {emsg}"
    if "QuotaStopError" in txt:
        return "quota_stop"
    if "HarnessError" in txt or "agy" in txt.lower():
        return "harness_error"
    txt_low = txt.lower()
    if "failed to solve" in txt_low or "failed to build" in txt_low or (
        "compose" in txt_low and "build" in txt_low and "could not resolve container" not in txt_low
    ):
        return "build_error"
    if "AgentTimeoutError" in txt or "Timeout" in etype:
        return "ok"
    return "other_error"


async def get_gemini_quota():
    """Return (weekly_rem, weekly_reset, five_h_rem, five_h_reset)."""
    env = dict(os.environ)
    env["PATH"] = f"{LOCAL_BIN}:/usr/local/bin:{env.get('PATH', '')}"
    try:
        p = await asyncio.create_subprocess_exec(
            AGY_BIN, "usage", "--json",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        out, err = await asyncio.wait_for(p.communicate(), 60)
        out_s = out.decode(errors="replace").strip()
        err_s = err.decode(errors="replace").strip()
        if not out_s:
            log(f"quota check error: empty stdout (rc={p.returncode}, stderr={err_s[:200]})")
            return None, None, None, None
        data = json.loads(out_s)
        groups = ((data.get("command") or {}).get("data") or {}).get("groups") or []
        for g in groups:
            if g.get("name") == "Gemini Models":
                weekly = weekly_reset = five_h = five_h_reset = None
                for b in g.get("buckets") or []:
                    if b.get("id") == "gemini-weekly":
                        weekly = float(b["remaining_fraction"])
                        weekly_reset = b.get("reset_time")
                    elif b.get("id") == "gemini-5h":
                        five_h = float(b["remaining_fraction"])
                        five_h_reset = b.get("reset_time")
                return weekly, weekly_reset, five_h, five_h_reset
        log(f"quota check warning: Gemini Models group missing (stderr={err_s[:200]})")
    except Exception as e:
        log(f"quota check error: {e}")
    return None, None, None, None


def kill_active_procs():
    for name, p in list(ACTIVE_PROCS.items()):
        if p.returncode is None:
            try:
                log(f"terminating in-flight cell {name} (pid={p.pid}) at weekly reset cutoff")
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
            except Exception:
                try:
                    p.terminate()
                except Exception:
                    pass


def cleanup_stray_containers():
    try:
        ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True, text=True, timeout=30).stdout.split()
        if ids:
            subprocess.run(["docker", "rm", "-f", *ids], capture_output=True, timeout=60)
        subprocess.run(["docker", "network", "prune", "-f"], capture_output=True, timeout=60)
    except Exception as e:
        log(f"container cleanup warning: {e}")


async def run_cell(m: str, c: str, t: str):
    name = cell_name(m, c, t)
    jd = os.path.join(ROOT, "jobs", name)
    if os.path.exists(jd):
        shutil.rmtree(jd)
    args = [
        HARBOR, "run", "-p", os.path.join(TASKS_DIR, t),
        "-a", "gemini_ablation_agent:GeminiAblationAgent",
        "--ak", f"model={MODEL_SLUG}",
        "--ak", f"wall_sec={WALL_SEC}",
        "--ak", "stop_weekly_remaining=0",
        "--cpus", "ignore", "--memory", "ignore",
        "-o", os.path.join(ROOT, "jobs"), "--job-name", name,
    ]
    for kv in CONFIGS[c]:
        args += ["--ak", kv]
    env = dict(os.environ)
    env["PATH"] = f"{LOCAL_BIN}:/usr/local/bin:{env.get('PATH', '')}"
    env.update(HARBOR_TELEMETRY="0", PYTHONPATH=ROOT)
    with open(os.path.join(ROOT, "logs", name + ".log"), "w") as lf:
        p = await asyncio.create_subprocess_exec(
            *args,
            stdout=lf,
            stderr=subprocess.STDOUT,
            cwd=ROOT,
            env=env,
            start_new_session=True,
        )
        ACTIVE_PROCS[name] = p
        try:
            await p.wait()
        finally:
            ACTIVE_PROCS.pop(name, None)
    return cell_outcome(name)


def run_aggregate():
    try:
        subprocess.run(
            [sys.executable, os.path.join(ROOT, "aggregate_gemini.py"), "--pivot", "--combined"],
            capture_output=True, text=True, timeout=60, cwd=ROOT,
        )
    except Exception as e:
        log(f"aggregate error: {e}")


def disk_cleanup():
    try:
        out = subprocess.run(
            ["docker", "system", "df", "--format", "{{.Type}} {{.Size}}"],
            capture_output=True, text=True, timeout=60,
        ).stdout
        gb = 0.0
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                v = parts[-1]
                mult = {"GB": 1, "MB": 1e-3, "kB": 1e-6, "B": 1e-9, "TB": 1e3}
                for u, k in sorted(mult.items(), key=lambda x: -len(x[0])):
                    if v.endswith(u):
                        try:
                            gb += float(v[:-len(u)]) * k
                        except ValueError:
                            pass
                        break
        if gb > 40:
            log(f"docker usage {gb:.1f} GB > 40 GB: pruning unused images/build cache")
            subprocess.run(["docker", "image", "prune", "-af"], capture_output=True, timeout=600)
            subprocess.run(["docker", "builder", "prune", "-af"], capture_output=True, timeout=600)
    except Exception as e:
        log(f"disk cleanup failed: {e}")


async def main():
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "jobs"), exist_ok=True)
    os.makedirs(EMPTY, exist_ok=True)

    # Capture initial weekly reset time
    init_weekly, init_weekly_reset, init_5h, init_5h_reset = await get_gemini_quota()
    reset_override = os.environ.get("STOP_AT_UTC")
    target_reset_str = reset_override or init_weekly_reset
    reset_epoch = parse_iso_utc(target_reset_str)
    if reset_epoch is None:
        raise SystemExit(f"Could not determine weekly reset time (got {target_reset_str!r})")
    drain_epoch = reset_epoch - DRAIN_BEFORE_RESET_SEC
    min_weekly_seen = init_weekly

    st = load_state()
    matched_tasks = get_matched_hn_tasks()
    queue = [(MODEL, c, t) for t in matched_tasks for c in ACTIVE_CONFIGS]

    pending = []
    for m, c, t in queue:
        name = cell_name(m, c, t)
        out = cell_outcome(name)
        if out == "ok" or t in st["unbuildable"]:
            continue
        if out is not None and st["attempts"].get(name, 0) >= MAX_ATTEMPTS:
            continue
        pending.append((m, c, t))

    drain_local = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(drain_epoch))
    reset_local = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(reset_epoch))
    log(
        f"carbon burst queue: {len(pending)} cells pending (of {len(queue)} total across {len(matched_tasks)} tasks), "
        f"model={MODEL_SLUG}, PAR={PAR}, wall_sec={WALL_SEC}, stop_weekly_remaining={STOP_WEEKLY_REMAINING*100:.1f}%"
    )
    log(
        f"weekly reset cutoff: drain new launches at {drain_local}, hard stop at {reset_local} "
        f"({target_reset_str}; initial weekly={init_weekly*100:.1f}% 5h={init_5h*100:.1f}%)"
    )

    running = set()
    running_meta = {}
    last_quota = {"weekly": init_weekly, "five_h": init_5h}
    run_status = "RUNNING"
    sem = asyncio.Semaphore(PAR)
    done_count = 0
    stop_new_launches = False
    stop_reason = None
    abort_run = False
    consec_quota_errs = 0
    tasks = set()
    progress_path = os.path.join(ROOT, "PROGRESS.md")

    def refresh_progress():
        try:
            write_progress_md(
                progress_path,
                {
                    "status": run_status,
                    "active_configs": ACTIVE_CONFIGS,
                    "models": [(MODEL, MODEL_SLUG)],
                    "par": PAR,
                    "stop_weekly_remaining": STOP_WEEKLY_REMAINING,
                    "weekly_rem": last_quota["weekly"],
                    "five_h_rem": last_quota["five_h"],
                    "pending_count": len(pending),
                    "total_count": len(queue),
                    "running": dict(running_meta),
                    "unbuildable": list(st["unbuildable"]),
                    "recent_logs": list(RECENT_LOGS),
                },
            )
        except Exception as e:
            log(f"progress render error: {e}")

    async def progress_heartbeat():
        while True:
            await asyncio.sleep(60)
            refresh_progress()

    async def reset_watchdog():
        nonlocal stop_new_launches, stop_reason, run_status
        while True:
            now = time.time()
            if now >= drain_epoch and not stop_new_launches:
                stop_new_launches = True
                stop_reason = "weekly_reset"
                run_status = f"DRAINING (weekly reset at {reset_local})"
                log(
                    f"DRAIN: within {DRAIN_BEFORE_RESET_SEC}s of weekly reset ({reset_local}); "
                    f"halting new launches, draining {len(running)} in-flight cell(s)"
                )
                refresh_progress()
            if now >= reset_epoch:
                stop_new_launches = True
                stop_reason = "weekly_reset"
                if ACTIVE_PROCS:
                    log(
                        f"HARD STOP: reached weekly reset ({reset_local}); "
                        f"terminating {len(ACTIVE_PROCS)} remaining in-flight cell(s) so new weekly quota stays untouched"
                    )
                    kill_active_procs()
                else:
                    log(f"STOP: reached weekly reset ({reset_local}) with no in-flight cells")
                run_status = "STOPPED (weekly quota reset)"
                refresh_progress()
                return
            await asyncio.sleep(10)

    refresh_progress()
    hb_task = asyncio.create_task(progress_heartbeat())
    wd_task = asyncio.create_task(reset_watchdog())

    async def worker(cell):
        nonlocal done_count, stop_new_launches, stop_reason, run_status
        m, c, t = cell
        name = cell_name(m, c, t)
        try:
            st["attempts"][name] = st["attempts"].get(name, 0) + 1
            st["status"][name] = "running"
            save_state(st)
            t0 = time.time()
            out = await run_cell(m, c, t)
            if stop_reason == "weekly_reset" and out != "ok":
                st["status"][name] = "stopped_at_reset"
                log(f"stopped {name} at weekly reset cutoff after {(time.time() - t0) / 60:.1f} min")
            else:
                st["status"][name] = out or "unfinished"
                log(
                    f"finished {name}: {out} in {(time.time() - t0) / 60:.1f} min "
                    f"(attempt {st['attempts'][name]})"
                )
                if out == "build_error":
                    if t not in st["unbuildable"]:
                        st["unbuildable"].append(t)
                    log(f"task {t} marked unbuildable; skipping its other cells")
                elif (
                    out in ("harness_error", "other_error", None)
                    and st["attempts"][name] < MAX_ATTEMPTS
                    and not stop_new_launches
                ):
                    pending.append(cell)
            save_state(st)
            done_count += 1
            run_aggregate()
            if done_count % 6 == 0 and not stop_new_launches:
                disk_cleanup()
        finally:
            running.discard(name)
            running_meta.pop(name, None)
            refresh_progress()
            sem.release()

    while (pending and not stop_new_launches) or running:
        if stop_new_launches or not pending:
            await asyncio.sleep(5)
            continue
        await sem.acquire()
        if stop_new_launches:
            sem.release()
            continue
        pending[:] = [x for x in pending if x[2] not in st["unbuildable"]]
        if not pending:
            sem.release()
            continue

        weekly_rem, weekly_reset, five_h_rem, five_h_reset = await get_gemini_quota()
        if weekly_rem is None:
            consec_quota_errs += 1
            sem.release()
            if consec_quota_errs >= 5:
                log("ERROR: 5 consecutive quota check failures; aborting new launches")
                abort_run = True
                stop_new_launches = True
                stop_reason = "quota_err"
                run_status = "ABORTED (quota check failures)"
                refresh_progress()
                break
            wait_s = min(30 * consec_quota_errs, 180)
            log(f"quota check unavailable ({consec_quota_errs}/5); sleeping {wait_s}s before retry")
            refresh_progress()
            await asyncio.sleep(wait_s)
            continue
        consec_quota_errs = 0
        last_quota["weekly"] = weekly_rem
        last_quota["five_h"] = five_h_rem
        w_str = f"{weekly_rem*100:.1f}%"
        f_str = f"{five_h_rem*100:.1f}%" if five_h_rem is not None else "unknown"
        log(f"quota: weekly_remaining={w_str} 5h_remaining={f_str} reset={weekly_reset}")
        refresh_progress()

        # Detect weekly reset from API (reset_time changed OR weekly jumped up >= 15%)
        reset_detected = (
            (init_weekly_reset and weekly_reset and weekly_reset != init_weekly_reset)
            or (min_weekly_seen is not None and weekly_rem >= min_weekly_seen + 0.15)
            or (time.time() >= drain_epoch)
        )
        if min_weekly_seen is None or weekly_rem < min_weekly_seen:
            min_weekly_seen = weekly_rem

        if reset_detected:
            log(
                f"STOP: weekly quota reset detected or within drain window "
                f"(weekly={w_str}, reset={weekly_reset} vs init={init_weekly_reset}). Halting new launches."
            )
            stop_new_launches = True
            stop_reason = "weekly_reset"
            if (init_weekly_reset and weekly_reset and weekly_reset != init_weekly_reset) or (
                min_weekly_seen is not None and weekly_rem >= min_weekly_seen + 0.15
            ):
                kill_active_procs()
            run_status = "STOPPED (weekly quota reset)"
            st["stopped_for_quota"] = True
            save_state(st)
            refresh_progress()
            sem.release()
            continue

        if weekly_rem <= STOP_WEEKLY_REMAINING:
            log(
                f"STOP: weekly quota exhausted ({w_str} <= {STOP_WEEKLY_REMAINING*100:.1f}%). "
                f"Draining {len(running)} in-flight cell(s) and stopping."
            )
            stop_new_launches = True
            stop_reason = "weekly_exhausted"
            run_status = "STOPPING (weekly quota exhausted)"
            st["stopped_for_quota"] = True
            save_state(st)
            refresh_progress()
            sem.release()
            continue

        if five_h_rem is not None and five_h_rem <= 0.01:
            log(f"5-hour limit depleted (resets {five_h_reset}); pausing up to {LIMIT_BACKOFF}s before re-check")
            run_status = f"PAUSED (5h limit; resets {five_h_reset})"
            refresh_progress()
            sem.release()
            slept = 0
            while slept < LIMIT_BACKOFF and not stop_new_launches:
                await asyncio.sleep(15)
                slept += 15
            if not stop_new_launches:
                run_status = "RUNNING"
            continue

        cell = pending.pop(0)
        name = cell_name(*cell)
        running.add(name)
        running_meta[name] = {"start_ts": time.time(), "attempt": st["attempts"].get(name, 0) + 1}
        log(f"start {name} ({len(pending)} pending, {len(running)} running)")
        refresh_progress()
        tk = asyncio.create_task(worker(cell))
        tasks.add(tk)
        tk.add_done_callback(tasks.discard)
        await asyncio.sleep(3)

    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    hb_task.cancel()
    wd_task.cancel()
    if stop_reason == "weekly_reset":
        cleanup_stray_containers()
    run_aggregate()
    save_state(st)
    if abort_run:
        run_status = "ABORTED (quota check failures)"
        log("carbon orchestrator aborted due to repeated quota check failures")
        refresh_progress()
        sys.exit(1)
    elif stop_reason == "weekly_reset":
        run_status = "STOPPED (weekly quota reset)"
        log("carbon orchestrator stopped cleanly at weekly quota reset")
        refresh_progress()
    elif stop_reason == "weekly_exhausted":
        run_status = "STOPPED (weekly quota exhausted)"
        log("carbon orchestrator stopped cleanly after exhausting weekly quota")
        refresh_progress()
    else:
        run_status = "DONE (queue exhausted)"
        log("carbon queue exhausted")
        refresh_progress()


if __name__ == "__main__":
    asyncio.run(main())
