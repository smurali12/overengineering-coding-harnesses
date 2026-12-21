"""Queue runner for native Claude Code / Codex full-vs-bare cells on Terminal-Bench.

    python run.py check                                  prerequisites only; no model calls
    python run.py plan  [--harness claude,codex] [--tasks pilot] [--repeats 1]
    python run.py go    [same options] [--par 2] [--smoke-only]

`plan` prints the queue and the exact harbor command of the first cell. Only `go` launches
anything. Each harness starts with one smoke cell (full on the first task); the rest of that
harness's queue waits until the smoke cell is valid, its preset delivery is verified, and no
credential appears in its job folder.

A cell is <harness>__<model>__<preset>__<task>, written to jobs/<cell>/ with its Harbor output in
logs/<cell>.log. Finished valid cells are skipped on a re-run; earlier attempts of a cell that is
run again move to jobs_replaced/. Create a file named STOP here to stop starting cells.

Subscription auth (kept outside the repo, see README):
  $NATIVE_SECRETS/claude-oauth-token      output of `claude setup-token`
  $NATIVE_SECRETS/codex-home/auth.json    from `CODEX_HOME=$NATIVE_SECRETS/codex-home codex login`
NATIVE_SECRETS defaults to ~/.config/researcheval-native.
"""

import argparse
import asyncio
import fcntl
import glob
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO))

import audit  # noqa: E402
import presets as P  # noqa: E402

DEFAULT_TASKS = REPO / "tb_opencode" / ".local" / "terminal-bench" / "tasks"
TASKS_DIR = Path(os.environ.get("TASKS_DIR") or DEFAULT_TASKS)
TB_REVISION = "4070d6cef56a7d20cb5dc98d5e10ada88a6b9440"
HARBOR = os.environ.get("HARBOR") or str(ROOT / ".venv" / "bin" / "harbor")
SECRETS = Path(os.environ.get("NATIVE_SECRETS") or "~/.config/researcheval-native").expanduser()
CLAUDE_TOKEN = SECRETS / "claude-oauth-token"
CODEX_AUTH = SECRETS / "codex-home" / "auth.json"
JOBS = ROOT / "jobs"
LOGS = ROOT / "logs"
REPLACED = ROOT / "jobs_replaced"
STOP = ROOT / "STOP"
LOCK = ROOT / "runner.lock"

# Models per harness, as Harbor model names, and the reasoning effort both presets share.
MODELS = {"claude": ["claude-opus-5-5"], "codex": ["gpt-6.3-astra"]}
PROVIDER = {"claude": "anthropic", "codex": "openai"}
EFFORT = {"claude": None, "codex": "high"}  # None: the CLI's default
AGENT = {"claude": "native_agents:NativeClaudeCode", "codex": "native_agents:NativeCodex"}

# Same agent wall-clock cap for both presets. Most TB 4.1 tasks allow 8 hours; the custom-loop
# study used 25 minutes. Tasks with a shorter own limit keep it.
WALL_CAP_SEC = 3600

TASK_SETS = {
    "pilot": ["session-window-debug", "embedding-drift-monitor"],
    # The six tasks with archived Claude Code (custom loop) and direct-API Opus 5.5 results.
    "parley6": [
        "embedding-drift-monitor", "session-window-debug", "bun-sourcemap-leak",
        "wal-recovery-ordering", "mvcc-lsm-compaction", "cargo-flight-dispatch",
    ],  # fmt: skip
}
VALID = {"ok", "timeout"}
MAX_ATTEMPTS = 2  # per cell per runner session; limit-stopped attempts don't count


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOGS.mkdir(exist_ok=True)
    with open(LOGS / "runner.log", "a") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------- tasks and cells
def eligible_tasks():
    from tb_ablation.orchestrate import EXCLUDE, unbuildable

    skip = EXCLUDE | unbuildable()
    return sorted(
        d.name for d in TASKS_DIR.iterdir() if (d / "task.toml").is_file() and d.name not in skip
    )


def resolve_tasks(spec):
    if spec == "all":
        return eligible_tasks()
    names = TASK_SETS.get(spec) or [t.strip() for t in spec.split(",") if t.strip()]
    missing = [t for t in names if not (TASKS_DIR / t / "task.toml").is_file()]
    if missing:
        raise SystemExit(f"unknown tasks: {missing}")
    return names


def agent_timeout_multiplier(task):
    with open(TASKS_DIR / task / "task.toml", "rb") as f:
        own = float(tomllib.load(f).get("agent", {}).get("timeout_sec") or WALL_CAP_SEC)
    return round(min(1.0, WALL_CAP_SEC / own), 6)


SOL_LUNA = ("gpt-6.2-sol", "gpt-6-luna")
EFFORTS = ("low", "medium", "high")


def cell(harness, model, preset, task, effort=None):
    if effort is not None:
        if harness != "codex" or model not in SOL_LUNA or effort not in EFFORTS:
            raise ValueError("unsupported assignment")
        return f"{harness}__{model}__{effort}__{preset}__{task}"
    return f"{harness}__{model}__{preset}__{task}"


def build_queue(harnesses, tasks, repeats, *, matrix=False):
    """Cells in run order: per task, full and bare back to back, alternating which goes first."""
    queue = []
    for r in range(1, repeats + 1):
        suffix = "" if r == 1 else f"_r{r}"
        for i, task in enumerate(tasks):
            order = ("full", "bare") if (i + r) % 2 else ("bare", "full")
            if r == 1 and i == 0:
                order = ("full", "bare")  # the smoke cell is full on the first task
            for h in harnesses:
                if matrix:
                    if h != "codex" or repeats != 1 or tasks != TASK_SETS["parley6"]:
                        raise ValueError("the Sol/Luna allocation is fixed")
                    for model in SOL_LUNA:
                        for effort in EFFORTS:
                            queue.extend(cell(h, model, p, task, effort) for p in order)
                    continue
                for m in MODELS[h]:
                    queue += [cell(h, m, p + suffix, task) for p in order]
    return queue


def harbor_args(name):
    harness, model, preset, task, _ = audit.parse_cell(name)
    args = [
        HARBOR, "run", "-p", str(TASKS_DIR / task), "-a", AGENT[harness],
        "-m", f"{PROVIDER[harness]}/{model}", "--ak", f"preset={preset}",
        "--agent-timeout-multiplier", str(agent_timeout_multiplier(task)),
        "--cpus", "ignore", "--memory", "ignore", "-n", "1",
        "-o", str(JOBS), "--job-name", name,
    ]  # fmt: skip
    effort = audit.cell_effort(name)
    if effort:
        from phase3.containment import NETWORK
        args[args.index("-a") + 1] = "isolated:SeparatedCodex"
        args += ["--extra-docker-compose", str(NETWORK), "--max-retries", "0"]
    effort = effort or EFFORT[harness]
    if effort:
        args += ["--ak", f"reasoning_effort={effort}"]
    return args


def harbor_env(harness):
    """Environment for one harbor process: only that harness's subscription credential."""
    drop = {
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
        "CODEX_API_KEY", "CODEX_AUTH_JSON_PATH", "TASKS_DIR", "PYTHONPATH",
    }  # fmt: skip
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(HARBOR_TELEMETRY="0", PYTHONPATH=str(ROOT))
    if harness == "claude":
        env.update(CLAUDE_CODE_OAUTH_TOKEN=CLAUDE_TOKEN.read_text().strip(), CLAUDE_FORCE_OAUTH="1")
    else:
        env.update(CODEX_AUTH_JSON_PATH=str(CODEX_AUTH), CODEX_FORCE_AUTH_JSON="1")
    return env


# ---------------------------------------------------------------- safety checks
def credential_strings():
    needles = []
    if CLAUDE_TOKEN.exists():
        needles.append(CLAUDE_TOKEN.read_text().strip())
    if CODEX_AUTH.exists():
        try:
            data = json.loads(CODEX_AUTH.read_text())
            tokens = data.get("tokens") or {}
            needles += [v for k, v in tokens.items() if k != "account_id" and isinstance(v, str)]
            if isinstance(data.get("OPENAI_API_KEY"), str):
                needles.append(data["OPENAI_API_KEY"])
        except json.JSONDecodeError:
            pass
    return needles


def _scan(path, needles):
    path = str(path)
    needles = [n.encode() for n in needles if n and len(n) >= 16]
    files = [path] if os.path.isfile(path) else glob.glob(os.path.join(path, "**", "*"), recursive=True)
    hits = []
    for f in files:
        if os.path.isfile(f) and os.path.getsize(f) < 200_000_000:
            with open(f, "rb") as fh:
                data = fh.read()
            if any(n in data for n in needles):
                hits.append(f)
    return hits


def secrets_in(path):
    """Files under path (or path itself) containing a saved credential string."""
    return _scan(path, credential_strings())


secrets_in.__wrapped__ = _scan  # scan for given strings (used by the end-to-end check)


def check(harnesses, quiet=False):
    """Prerequisites. Returns a list of problems (empty when ready)."""
    problems = []

    def need(ok, msg):
        if not ok:
            problems.append(msg)

    need(Path(HARBOR).exists() or shutil.which(HARBOR), f"harbor not found at {HARBOR}")
    rev = subprocess.run(["git", "-C", str(TASKS_DIR.parent), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()  # fmt: skip
    need(rev == TB_REVISION, f"Terminal-Bench at {TASKS_DIR.parent} is {rev or 'missing'}, "
                             f"expected {TB_REVISION}")  # fmt: skip
    docker = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                            capture_output=True, text=True)  # fmt: skip
    need(docker.returncode == 0, "docker is not running (colima start?)")
    for name, path in (("claude", CLAUDE_TOKEN), ("codex", CODEX_AUTH)):
        if name not in harnesses:
            continue
        if not path.exists():
            hint = (
                "run `claude setup-token` and save the token there"
                if name == "claude"
                else f"run `CODEX_HOME={CODEX_AUTH.parent} codex login`"
            )
            problems.append(f"{name}: no credential at {path} ({hint})")
        elif stat.S_IMODE(path.stat().st_mode) & 0o077:
            problems.append(f"{name}: {path} is readable by others; chmod 600 it")
    if SECRETS.resolve().is_relative_to(REPO.resolve()):
        problems.append(f"NATIVE_SECRETS ({SECRETS}) must be outside the repository")
    if not quiet:
        print(f"tasks:   {TASKS_DIR} @ {rev[:12] or '?'}")
        print(f"harbor:  {HARBOR}")
        print(f"docker:  {docker.stdout.strip() or 'not running'}")
        print(f"secrets: {SECRETS}")
        print(f"pinned:  Claude Code {P.CLAUDE_CODE_VERSION}, Codex {P.CODEX_VERSION}")
        for p in problems:
            print("PROBLEM:", p)
        print("ready" if not problems else f"{len(problems)} problem(s)")
    return problems


# ---------------------------------------------------------------- usage guards
def claude_usage():
    """(session %, week %) used, from `claude -p /usage` on this host (costs no usage)."""
    from tb_ablation.orchestrate import usage

    return usage()


def reset_time(message, now):
    """Codex prints try-again times in local time, e.g. 'Dec 20th, 2026 3:05 PM'."""
    cleaned = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", message, flags=re.I)
    m = re.search(r"([A-Za-z]+ \d{1,2}, \d{4}) (?:at )?(\d{1,2}:\d{2} [AP]M)", cleaned, re.I)
    if m:
        for fmt in ("%b", "%B"):
            try:
                ts = datetime.strptime(" ".join(m.groups()), fmt + " %d, %Y %I:%M %p").timestamp()
                if ts > now:
                    return ts
            except ValueError:
                continue
    return now + 1800


def codex_pause_until(row):
    """Seconds since epoch until which Codex should not start cells, or 0."""
    if row.get("status") == "limit":
        log(f"codex limit: {row.get('reason', '')[:120]}")
        return reset_time(row.get("reason", ""), time.time())
    try:
        rl = json.loads(row.get("rate_limits") or "null") or {}
    except json.JSONDecodeError:
        return 0
    worst = 0
    for window in ("primary", "secondary"):
        w = rl.get(window) or {}
        try:
            if float(w.get("used_percent") or 0) >= ARGS.start_max:
                # resets_at is Unix seconds (codex-rs RateLimitWindow at the pinned tag)
                worst = max(worst, float(w.get("resets_at") or time.time() + 1800))
        except (TypeError, ValueError):
            worst = max(worst, time.time() + 1800)
    if rl.get("rate_limit_reached_type"):
        worst = max(worst, time.time() + 1800)
    return worst


# ---------------------------------------------------------------- running
class Runner:
    def __init__(self, queue, par, codex_par, smoke_only, guard=None):
        self.guard = guard
        self.queue = [c for c in queue if self.status(c) not in VALID]
        self.done_before = len(queue) - len(self.queue)
        self.par, self.codex_par, self.smoke_only = par, codex_par, smoke_only
        self.running = {}  # cell -> asyncio.subprocess.Process
        self.smoked = {h: self.smoke_passed(h, queue) for h in ("claude", "codex")}
        self.blocked = {}  # harness -> reason
        self.pause = {"claude": 0.0, "codex": 0.0}
        self.claude_used = (0, 0)
        self.last_usage = 0.0
        self.attempts = {}
        self.gave_up = {}  # cell -> last status

    @staticmethod
    def status(name):
        return audit.inspect_cell(str(JOBS), name)["status"]

    def smoke_passed(self, harness, queue):
        first = next((c for c in queue if c.startswith(harness + "__")), None)
        return first is not None and self.status(first) in VALID

    def harness_running(self, h):
        return sum(1 for c in self.running if c.startswith(h + "__"))

    def next_cell(self):
        now = time.time()
        for c in self.queue:
            h = c.split("__")[0]
            if c in self.running or h in self.blocked or now < self.pause[h]:
                continue
            if not self.smoked[h] and (self.harness_running(h) or c != self.first_of(h)):
                continue  # only the smoke cell runs until it passes
            if self.smoke_only and self.smoked[h]:
                continue
            if h == "codex" and self.harness_running("codex") >= self.codex_par:
                continue
            if h == "claude" and max(self.claude_used) >= ARGS.start_max:
                continue
            return c
        return None

    def first_of(self, h):
        return next((c for c in self.queue if c.startswith(h + "__")), None)

    async def launch(self, name):
        try:
            await self._launch(name)
        except Exception as e:  # never let a crashed bookkeeping step relaunch a paid cell
            self.running.pop(name, None)
            harness = name.split("__")[0]
            if name in self.queue:
                self.queue.remove(name)
            self.gave_up[name] = "runner_error"
            if self.guard:
                raise
            self.blocked[harness] = f"runner error on {name}: {e!r}"[:200]
            log(f"{harness}: queue stopped; {self.blocked[harness]}")

    async def _launch(self, name):
        if self.guard and not await self.guard.before(self, name):
            return
        harness = name.split("__")[0]
        job = JOBS / name
        if job.exists():
            dest = REPLACED / (str(time.time_ns()) if self.guard else time.strftime("%Y%m%d-%H%M%S"))
            dest.mkdir(parents=True, exist_ok=True)
            job.rename(dest / name)
            if (LOGS / f"{name}.log").exists():
                (LOGS / f"{name}.log").rename(dest / f"{name}.log")
        JOBS.mkdir(exist_ok=True)
        LOGS.mkdir(exist_ok=True)
        lf = open(LOGS / f"{name}.log", "w")
        proc = await asyncio.create_subprocess_exec(
            *harbor_args(name), stdout=lf, stderr=subprocess.STDOUT, cwd=ROOT,
            env=self.guard.environment(name) if self.guard else harbor_env(harness), start_new_session=True,
        )  # fmt: skip
        self.running[name] = proc
        self.attempts[name] = self.attempts.get(name, 0) + 1
        log(f"start {name} (attempt {self.attempts[name]})")
        t0 = time.time()
        await proc.wait()
        lf.close()
        self.running.pop(name, None)
        if self.guard:
            self.guard.after(name, proc.returncode)
        self.after(name, (time.time() - t0) / 60)

    def after(self, name, minutes):
        harness = name.split("__")[0]
        row = audit.inspect_cell(str(JOBS), name)
        tests = f"{row.get('tests_passed')}/{row.get('tests_total')}"
        log(f"done  {name}: {row['status']} reward={row.get('reward')} tests={tests} "
            f"tools={row.get('tool_calls')} in {minutes:.1f} min {row.get('reason', '')[:100]}")  # fmt: skip
        if row["status"] == "limit":
            self.attempts[name] -= 1
        if name in self.queue and row["status"] in VALID:
            self.queue.remove(name)
        elif name in self.queue and self.attempts[name] >= MAX_ATTEMPTS:
            self.queue.remove(name)
            self.gave_up[name] = row["status"]
            log(f"giving up on {name} after {MAX_ATTEMPTS} attempts ({row['status']})")
        leaks = [] if self.guard else secrets_in(str(JOBS / name)) + secrets_in(str(LOGS / f"{name}.log"))
        if leaks:
            self.stop_all(f"credential found in {leaks[:3]}; do not commit these folders")
            return
        if row["status"] == "delivery_mismatch":
            self.stop_all(f"{name} did not run its preset: {row['reason']}")
        elif row["status"] == "auth_error":
            self.blocked[harness] = f"sign-in failed: {row['reason'][:120]}"
            log(f"{harness}: queue stopped; {self.blocked[harness]}")
        elif not self.smoked[harness]:
            if row["status"] in VALID:
                self.smoked[harness] = True
                log(f"{harness}: smoke cell passed; starting its queue")
            elif row["status"] != "limit":
                self.blocked[harness] = f"smoke cell {row['status']}: {row['reason'][:120]}"
                log(f"{harness}: queue stopped; {self.blocked[harness]}")
        if harness == "codex":
            until = codex_pause_until(row)
            if until > time.time():
                self.pause["codex"] = until
                log(f"codex: paused until {datetime.fromtimestamp(until):%Y-%m-%d %H:%M}")
        elif row["status"] == "limit":
            self.pause["claude"] = time.time() + 900
            self.last_usage = 0

    def stop_all(self, why):
        log(f"STOPPING ALL: {why}")
        self.blocked = {"claude": why, "codex": why}
        for name, proc in list(self.running.items()):
            try:
                os.killpg(proc.pid, signal.SIGINT)
                log(f"interrupted {name}")
            except ProcessLookupError:
                pass

    def refresh_claude_usage(self):
        if time.time() - self.last_usage < 60:
            return
        self.last_usage = time.time()
        try:
            self.claude_used = claude_usage()
        except Exception as e:
            self.claude_used = (100, 100)
            log(f"claude usage check failed ({e}); not starting Claude cells")
            return
        s, w = self.claude_used
        if max(s, w) >= ARGS.stop_at and self.harness_running("claude"):
            log(f"claude usage session {s}% week {w}% >= {ARGS.stop_at}%: interrupting Claude cells")
            for name, proc in list(self.running.items()):
                if name.startswith("claude__"):
                    os.killpg(proc.pid, signal.SIGINT)

    def waiting_reason(self):
        """Why no cell can start now, or None if the remaining cells are all blocked."""
        left = [c for c in self.queue if c.split("__")[0] not in self.blocked]
        if self.smoke_only:
            left = [c for c in left if not self.smoked[c.split("__")[0]]]
        if not left:
            return None
        reasons = []
        for h in sorted({c.split("__")[0] for c in left}):
            if self.pause[h] > time.time():
                reasons.append(f"{h} paused until {datetime.fromtimestamp(self.pause[h]):%H:%M}")
            elif h == "claude" and max(self.claude_used) >= ARGS.start_max:
                reasons.append(f"claude usage {self.claude_used} >= {ARGS.start_max}%")
        return "; ".join(reasons) or "busy"

    async def main(self):
        log(f"queue: {len(self.queue)} cells to run, {self.done_before} already valid; "
            f"par={self.par} codex_par={self.codex_par} start below {ARGS.start_max}% "
            f"stop at {ARGS.stop_at}% wait={ARGS.wait}")  # fmt: skip
        tasks, said = set(), None
        while not STOP.exists():
            if any(c.startswith("claude__") for c in self.queue) and "claude" not in self.blocked:
                self.refresh_claude_usage()
            nxt = self.next_cell() if len(self.running) < self.par else None
            if nxt:
                t = asyncio.create_task(self.launch(nxt))
                if self.guard:
                    await t  # no preflight, refresh or launch can race another cell
                    continue
                tasks.add(t)
                t.add_done_callback(tasks.discard)
                await asyncio.sleep(3)
                continue
            if not self.running:
                why = self.waiting_reason()
                if why is None:
                    break
                if not ARGS.wait:
                    log(f"nothing can start ({why}); exiting (pass --wait to wait for resets)")
                    break
                if why != said:
                    log(f"waiting: {why}")
                    said = why
            await asyncio.sleep(10)
        if STOP.exists():
            log("STOP file present: not starting more cells")
        while self.running:
            await asyncio.sleep(10)
        for h, why in self.blocked.items():
            log(f"{h} blocked: {why}")
        for name, status in self.gave_up.items():
            log(f"gave up: {name} ({status})")
        log(f"runner finished; {len(self.queue)} cells not valid yet")


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("command", choices=["check", "plan", "go"])
    ap.add_argument("--components",action="store_true",help="only the two crossed Codex presets")
    ap.add_argument("--sol-luna", action="store_true", help="fixed 72-cell isolated Codex allocation")
    ap.add_argument("--harness", default="claude,codex")
    ap.add_argument("--tasks", default="pilot", help="pilot | parley6 | all | comma list")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--par", type=int, default=2, help="cells at once, all harnesses")
    ap.add_argument("--codex-par", type=int, default=1,
                    help="Codex cells at once; >1 risks auth refresh races")  # fmt: skip
    ap.add_argument("--start-max", type=int, default=70,
                    help="don't start cells once a usage window is this %% used")  # fmt: skip
    ap.add_argument("--stop-at", type=int, default=85,
                    help="interrupt Claude cells once a usage window is this %% used")  # fmt: skip
    ap.add_argument("--smoke-only", action="store_true", help="run only each harness's smoke cell")
    ap.add_argument("--wait", action="store_true",
                    help="wait out usage limits instead of exiting")  # fmt: skip
    ARGS = ap.parse_args()
    if ARGS.components:
        if ARGS.sol_luna:
            ap.error("choose one allocation")
        import components
        return components.dispatch(sys.modules[__name__], ARGS)
    if ARGS.sol_luna:
        import extension
        return extension.dispatch(sys.modules[__name__], ARGS)
    harnesses = [h.strip() for h in ARGS.harness.split(",") if h.strip()]
    if set(harnesses) - set(MODELS):
        raise SystemExit(f"unknown harness in {harnesses}")

    if ARGS.command == "check":
        sys.exit(1 if check(harnesses) else 0)
    queue = build_queue(harnesses, resolve_tasks(ARGS.tasks), ARGS.repeats)
    if ARGS.command == "plan":
        for c in queue:
            print(f"{Runner.status(c):18} {c}")
        print(f"\n{len(queue)} cells. First cell's command (credentials come from the environment):")
        print(" ".join(harbor_args(queue[0])))
        print(f"agent wall cap: {WALL_CAP_SEC / 60:.0f} min (task limit if shorter)")
        return
    problems = check(harnesses, quiet=True)
    if problems:
        raise SystemExit("not ready:\n  " + "\n  ".join(problems))
    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("another runner holds runner.lock") from None
        asyncio.run(Runner(queue, ARGS.par, ARGS.codex_par, ARGS.smoke_only).main())


ARGS = None

if __name__ == "__main__":
    main()
