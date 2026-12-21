"""Shared helpers for the Terminal-Bench ablation runners in experiments/.

Each cell is one `harbor run` job written to jobs/<model>__<config>__<task>/, with its Harbor
output in logs/<cell>.log. The experiment runners build queues of cells and call run_cell().

Environment:
  TASKS_DIR  Terminal-Bench tasks folder (default ~/terminal-bench/tasks)
  HARBOR     harbor executable (default: `harbor` on PATH)
  AGENT_CWD  folder the claude CLI runs in; it is reported to the model, so a neutral temp
             folder is used by default to keep the host path out of prompts
"""

import asyncio
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
TASKS_DIR = os.environ.get("TASKS_DIR") or os.path.expanduser("~/terminal-bench/tasks")
HARBOR = os.environ.get("HARBOR") or shutil.which("harbor") or "harbor"
STATE_DIR = os.path.join(ROOT, "state")
STATE = os.path.join(STATE_DIR, "orch_state.json")
UNBUILDABLE = os.path.join(STATE_DIR, "unbuildable_extra.json")
EMPTY = os.environ.setdefault(
    "AGENT_CWD", os.path.join(tempfile.gettempdir(), "tb_agent_workspace")
)

MODELS = ["haiku-4-5", "haiku-5-5", "sonnet-4-6", "sonnet-5-5", "opus-4-5", "opus-5-5"]

# Harness configs, in the order the experiments introduced them. Values are --ak overrides of
# the AblationAgent defaults (see ablation_agent.py).
BARE = ["plan=false", "tips=false", "verify=false"]
LONG = ["wall_sec=28800", "max_turns=400", "cmd_timeout=600", "window=40"]
LOOSE_LIMITS = ["max_turns=200", "wall_sec=3600", "cmd_timeout=600"]
CONFIGS = {
    # Exp 1-4: the full harness and single-component ablations
    "full": [],
    "no_plan": ["plan=false"],
    "no_tips": ["tips=false"],
    "no_truncate": ["truncate=false"],
    "no_verify": ["verify=false"],
    "bare": BARE,
    "full_r2": [],  # Exp 4b second repeats
    "bare_r2": BARE,
    "full_r3": [],  # Exp 7 further repeats
    "bare_r3": BARE,
    # Exp 5: the task's own 8-hour budget (Harbor's agent timeout is tripled too)
    "full_long": LONG,
    "bare_long": BARE + LONG,
    # Exp 6: cutting the harness below bare
    "none": BARE + ["truncate=false", "system=minimal"] + LOOSE_LIMITS,
    "short": BARE + ["truncate=false", "system=short"] + LOOSE_LIMITS,
    "lean": BARE + ["labels=false", "nudges=false", "window=10"] + LOOSE_LIMITS,
}
TIMEOUT_MULT = {"full_long": 3, "bare_long": 3}

PILOT = ["session-window-debug", "embedding-drift-monitor"]
EXCLUDE = {
    # need a GPU
    "fp8-rmsnorm-gemm",
    "jax-speedrun-gpu",
    "math-eval-grader",
    # needs reading a score image from a PDF; a text-only harness can't meaningfully attempt it
    "music-harmony",
    # request >= 16 GB RAM; the Colima VM has 8 GB
    "distributed-dedup",
    "live-database-cutover",
    "medical-claims-processing",
    "takens-embedding-lean",
    "uefi-bootkit",
    "wdm-design",
}
LIMIT_RE = re.compile(
    r"usage limit|hit your limit|limit reached|resets? (at|in)|rate.?limit|429|"
    r"overloaded|529|too many requests|out of (extra )?usage|weekly limit|5-hour",
    re.I,
)


def no_api_env(**extra):
    """os.environ without ANTHROPIC_API_KEY, so the CLI bills the subscription."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env.update(extra)
    return env


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def load_state():
    if os.path.exists(STATE):
        with open(STATE) as f:
            return json.load(f)
    return {"attempts": {}, "unbuildable": [], "status": {}}


def save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATE)


def unbuildable():
    """Tasks prebuild.py found impossible to build on arm64."""
    if not os.path.exists(UNBUILDABLE):
        return set()
    with open(UNBUILDABLE) as f:
        return set(json.load(f))


def eligible_tasks():
    """Every TB task that can run here: not excluded and not unbuildable."""
    skip = EXCLUDE | unbuildable()
    return sorted(
        d
        for d in os.listdir(TASKS_DIR)
        if os.path.isfile(os.path.join(TASKS_DIR, d, "task.toml")) and d not in skip
    )


def cell_name(m, c, t):
    return f"{m}__{c}__{t}"


def cell_outcome(name):
    """'ok' | 'harness_error' | 'build_error' | 'other_error' | None (not run / unfinished)."""
    jd = os.path.join(ROOT, "jobs", name)
    try:
        with open(os.path.join(jd, "result.json")) as f:
            if not json.load(f).get("finished_at"):
                return None
    except Exception:
        return None
    trials = [d for d in glob.glob(os.path.join(jd, "*__*")) if os.path.isdir(d)]
    if not trials:
        return "other_error"
    try:
        with open(os.path.join(trials[0], "result.json")) as f:
            res = json.load(f)
    except Exception:
        return "other_error"
    ex = res.get("exception_info")
    if not ex:
        return "ok"
    etype = ex.get("exception_type") or ""
    txt = etype + " " + (ex.get("exception_message") or "")
    if "HarnessError" in txt or "claude CLI" in txt:
        return "harness_error"
    if "compose" in txt and "build" in txt:
        return "build_error"
    if "AgentTimeoutError" in txt or "Timeout" in etype:
        return "ok"  # a timeout is a legitimate (failed) result
    return "other_error"


def pending(cells):
    """The cells that don't have a clean finished result yet."""
    return [c for c in cells if cell_outcome(cell_name(*c)) != "ok"]


async def probe(model):
    """True if the model answers; False if usage-limited or erroring."""
    os.makedirs(EMPTY, exist_ok=True)
    p = await asyncio.create_subprocess_exec(
        "claude", "-p", "--model", f"claude-{model}", "--tools", "", "--setting-sources", "",
        "--strict-mcp-config", "--no-session-persistence", "--output-format", "json", "Reply: OK",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, cwd=EMPTY, env=no_api_env(),
    )  # fmt: skip
    try:
        out, err = await asyncio.wait_for(p.communicate(), 180)
    except TimeoutError:
        p.kill()
        return False
    txt = out.decode(errors="replace") + err.decode(errors="replace")
    try:
        d = json.loads(out.decode())
        if not d.get("is_error"):
            return True
        txt = str(d.get("result"))
    except Exception:
        pass
    kind = "limited" if LIMIT_RE.search(txt) else "other error"
    log(f"probe {model}: {kind}: {txt.strip()[:160]}")
    return False


def usage():
    """(session %, week %) used, from `claude -p /usage` (costs no usage)."""
    os.makedirs(EMPTY, exist_ok=True)
    out = subprocess.run(
        ["claude", "-p", "/usage", "--setting-sources", "", "--strict-mcp-config",
         "--no-session-persistence"],
        capture_output=True, text=True, cwd=EMPTY, env=no_api_env(), timeout=120,
    ).stdout  # fmt: skip
    s = re.search(r"Current session:\s*(\d+)% used", out)
    w = re.search(r"Current week \(all models\):\s*(\d+)% used", out)
    if not s or not w:
        raise RuntimeError(f"could not read /usage: {out[:200]}")
    return int(s.group(1)), int(w.group(1))


def kill_all():
    """Stop every harbor run, agent CLI call and container."""
    subprocess.run(["pkill", "-9", "-f", "harbor run -p"])
    subprocess.run(["pkill", "-9", "-f", "claude -p --model claude-"])
    ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True, text=True).stdout.split()
    if ids:
        subprocess.run(["docker", "rm", "-f", *ids], capture_output=True)


async def run_cell(m, c, t):
    """Run one cell with Harbor (replacing any earlier attempt) and return its outcome."""
    name = cell_name(m, c, t)
    jd = os.path.join(ROOT, "jobs", name)
    if os.path.exists(jd):
        shutil.rmtree(jd)
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    os.makedirs(EMPTY, exist_ok=True)
    args = [
        HARBOR, "run", "-p", os.path.join(TASKS_DIR, t), "-a", "ablation_agent:AblationAgent",
        "--ak", f"model=claude-{m}", "--cpus", "ignore", "--memory", "ignore",
        "-o", os.path.join(ROOT, "jobs"), "--job-name", name,
    ]  # fmt: skip
    if c in TIMEOUT_MULT:
        args += ["--agent-timeout-multiplier", str(TIMEOUT_MULT[c])]
    for kv in CONFIGS[c]:
        args += ["--ak", kv]
    env = no_api_env(HARBOR_TELEMETRY="0", PYTHONPATH=ROOT)
    with open(os.path.join(ROOT, "logs", name + ".log"), "w") as lf:
        p = await asyncio.create_subprocess_exec(
            *args, stdout=lf, stderr=subprocess.STDOUT, cwd=ROOT, env=env
        )
        await p.wait()
    return cell_outcome(name)


def _docker_gb():
    out = subprocess.run(
        ["docker", "system", "df", "--format", "{{.Type}} {{.Size}}"],
        capture_output=True, text=True, timeout=60,
    ).stdout  # fmt: skip
    units = {"TB": 1e3, "GB": 1, "MB": 1e-3, "kB": 1e-6, "B": 1e-9}
    gb = 0.0
    for line in out.splitlines():
        v = line.split()[-1] if line.split() else ""
        for u, k in units.items():
            if v.endswith(u):
                try:
                    gb += float(v[: -len(u)]) * k
                except ValueError:
                    pass
                break
    return gb


def disk_cleanup(limit_gb=30):
    """Prune unused Docker images and build cache once they pass limit_gb."""
    try:
        gb = _docker_gb()
        if gb > limit_gb:
            log(f"docker usage {gb:.1f} GB > {limit_gb} GB: pruning unused images/build cache")
            subprocess.run(["docker", "image", "prune", "-af"], capture_output=True, timeout=600)
            subprocess.run(["docker", "builder", "prune", "-af"], capture_output=True, timeout=600)
    except Exception as e:
        log(f"disk cleanup failed: {e}")


def kill_at_hard_stop(running, tag):
    if running:
        log(f"{tag}: hard stop; killing unfinished: {sorted(running)}")
        kill_all()


async def run_guarded(queue, par, tag, start_max=44, stop_at=48):
    """Run cells `par` at a time while watching subscription usage.

    A cell starts only while both the 5-hour session and the week are below `start_max` % used,
    and everything is stopped if either reaches `stop_at` % (keeping usage above ~50% remaining).
    """
    queue = pending(queue)
    running = {}

    async def worker(cell):
        name = cell_name(*cell)
        t0 = time.time()
        try:
            out = await run_cell(*cell)
            log(f"{tag} finished {name}: {out} in {(time.time() - t0) / 60:.1f} min")
        finally:
            running.pop(name, None)

    log(f"{tag}: {len(queue)} cells, PAR={par}, start below {start_max}%, stop at {stop_at}%")
    last_check, s, w = 0.0, 0, 0
    while queue or running:
        if time.time() - last_check >= 60:
            try:
                s, w = usage()
            except Exception as e:
                log(f"{tag}: usage check failed ({e}); stopping to be safe")
                kill_all()
                break
            last_check = time.time()
            log(f"{tag}: usage session {s}% week {w}%; running {sorted(running)}")
            if max(s, w) >= stop_at:
                log(f"{tag}: usage {max(s, w)}% >= {stop_at}%; stopping all runs")
                kill_all()
                break
        if queue and len(running) < par:
            if max(s, w) < start_max:
                cell = queue.pop(0)
                running[cell_name(*cell)] = asyncio.create_task(worker(cell))
                log(f"{tag} start {cell_name(*cell)}")
                await asyncio.sleep(5)
                continue
            if not running:
                log(f"{tag}: usage {max(s, w)}% >= {start_max}%; not starting more")
                break
        await asyncio.sleep(10)
    log(f"{tag}: done; not run: {[cell_name(*c) for c in queue]}")
