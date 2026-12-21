"""Minimal ablatable terminal agent for Harbor / Terminal-Bench using `agy` CLI.

Mirrors tb_ablation/ablation_agent.py for apples-to-apples comparisons across Gemini models.
The model is called through `agy --input-format stream-json --output-format stream-json`,
with all built-in tools denied via `--settings` and an explicit harness override header.
The harness owns the loop: each turn the model returns one ```bash block, which runs in
the task container via environment.exec.

Harness components that can be switched off with --ak:
  tips=false      general-purpose system-prompt guidance (exploration, testing, etc.)
  plan=false      separate up-front planning call whose plan stays in context
  truncate=false  head+tail truncation of command output (a 60k hard cap still applies)
  verify=false    the one-time "check your work first" gate when the model says DONE
  window=N        keep only the last N turns of history (0 = keep all)
Other knobs: model, max_turns, wall_sec, cmd_timeout, stop_weekly_remaining.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import time
from pathlib import Path

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

EMPTY_CWD = Path(__file__).resolve().parent / ".empty_cwd"
LOCAL_BIN = os.path.expanduser("~/.local/bin")
AGY_BIN = os.environ.get("AGY_BIN") or shutil.which("agy") or os.path.join(LOCAL_BIN, "agy")

DENY_ALL_SETTINGS = json.dumps(
    {
        "permissions": {
            "deny": [
                "read_file(*)",
                "write_file(*)",
                "command(*)",
                "read_url(*)",
                "execute_url(*)",
                "mcp(*)",
            ]
        }
    }
)

HARNESS_OVERRIDE = (
    "# Harness Override (CRITICAL)\n"
    "You are running inside an external evaluation harness. Do NOT call any built-in tools "
    "(e.g., run_command, view_file, write_to_file, list_dir, grep_search, finish, etc.) — "
    "all built-in tools are disabled and do NOT have access to the task Docker container.\n"
    "Follow the System Instructions below strictly: respond in plain text only, with reasoning "
    "and one ```bash code block (or DONE when finished)."
)


def _bool(v, default):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes", "on"}


BASE_SYSTEM = """You are an autonomous agent operating a Linux terminal to complete a task inside a Docker container.

Each turn, reply with your brief reasoning followed by exactly ONE fenced code block:
```bash
<shell commands>
```
The block runs with `bash -lc` in a fresh shell starting at the container's working directory; cd and exported variables do NOT persist between turns. You will then see its exit code and output.
When the task is fully complete, reply with the single line DONE and no code block. No human will answer questions."""

TIPS = """
Guidance:
- Explore first: read the task's files, docs and any existing tests before changing anything.
- Make focused changes. Write files with heredocs (cat > file <<'EOF' ... EOF) or small python scripts.
- Test your work by running the code, writing quick checks for the stated requirements, and covering edge cases the task describes.
- Respect every constraint in the task (read-only files, output paths, formats). Do not delete or weaken existing tests.
- Long-running commands may time out; prefer bounded commands, and use `head`/`tail`/`grep` on large outputs.
- If something fails, read the error carefully and adjust; don't repeat the same failing command."""

PLAN_PROMPT = """Before running any commands, write a short numbered plan (at most 8 steps) for solving this task: what to inspect, what is likely wrong or required, and how you'll check the result. Don't include a code block."""

VERIFY_PROMPT = """You said DONE. Before finishing, check your work once against every requirement in the task: re-run the relevant code/tests, confirm the output files exist at the exact paths in the right format, and confirm you haven't broken any constraint. If everything checks out, reply DONE again; otherwise keep working."""


LIMIT_RE = re.compile(
    r"usage limit|hit your limit|limit reached|resets? (at|in)|rate.?limit|429|"
    r"overloaded|529|too many requests|out of (extra )?usage|weekly limit|5-hour|quota",
    re.I,
)
LIMIT_POLL_SEC = 600
CALL_TIMEOUT_SEC = 420
TIMEOUT_REPLY = (
    "(harness: your previous reply took too long and was discarded. Do not simulate tool "
    "calls or their results; reply concisely with one ```bash block.)"
)
MAX_LIMIT_WAIT = 7 * 3600


class HarnessError(RuntimeError):
    pass


class QuotaStopError(HarnessError):
    pass


async def check_gemini_quota() -> tuple[float | None, float | None]:
    """Return (weekly_remaining_fraction, 5h_remaining_fraction) for Gemini Models."""
    env = dict(os.environ)
    env["PATH"] = f"{LOCAL_BIN}:/opt/homebrew/bin:/usr/local/bin:{env.get('PATH', '')}"
    try:
        proc = await asyncio.create_subprocess_exec(
            AGY_BIN,
            "usage",
            "--json",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
        data = json.loads(out.decode(errors="replace"))
        groups = ((data.get("command") or {}).get("data") or {}).get("groups") or []
        for g in groups:
            if g.get("name") == "Gemini Models":
                weekly = None
                five_h = None
                for b in g.get("buckets") or []:
                    if b.get("id") == "gemini-weekly":
                        weekly = float(b["remaining_fraction"])
                    elif b.get("id") == "gemini-5h":
                        five_h = float(b["remaining_fraction"])
                return weekly, five_h
    except Exception:
        pass
    return None, None


class GeminiAblationAgent(BaseAgent):
    def __init__(
        self,
        *args,
        model="gemini-4-hydrogen-medium",
        tips=None,
        plan=None,
        truncate=None,
        verify=None,
        window=0,
        max_turns=30,
        wall_sec=1500,
        cmd_timeout=180,
        stop_weekly_remaining=0.40,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.cli_model = str(model)
        self.use_tips = _bool(tips, True)
        self.use_plan = _bool(plan, True)
        self.use_truncate = _bool(truncate, True)
        self.use_verify = _bool(verify, True)
        self.window = int(window)
        self.max_turns = int(max_turns)
        self.wall_sec = float(wall_sec)
        self.cmd_timeout = int(cmd_timeout)
        self.stop_weekly_remaining = float(stop_weekly_remaining)
        self.usage = {
            "input": 0,
            "cache_read": 0,
            "cache_write": 0,
            "output": 0,
            "thinking": 0,
            "cost_usd": 0.0,
            "calls": 0,
            "model_ids": set(),
            "safeguard_flags": 0,
            "output_cap_hits": 0,
            "call_timeouts": 0,
            "tool_attempts": 0,
        }
        self._consec_timeouts = 0
        self.paused_sec = 0.0

    @staticmethod
    def name() -> str:
        return "gemini-ablation-agent"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        EMPTY_CWD.mkdir(exist_ok=True)

    # ---------------------------------------------------------------- model
    async def _call(self, system: str, prompt: str) -> str:
        if self.usage["calls"] > 0 and self.usage["calls"] % 5 == 0:
            weekly_rem, _ = await check_gemini_quota()
            if weekly_rem is not None and weekly_rem <= self.stop_weekly_remaining - 0.01:
                raise QuotaStopError(
                    f"weekly quota threshold reached mid-run: {weekly_rem * 100:.1f}% remaining"
                )

        env = dict(os.environ)
        env["PATH"] = (
            f"{os.path.expanduser('~')}/.local/bin:/opt/homebrew/bin:/usr/local/bin:{env.get('PATH', '')}"
        )
        cmd = [
            AGY_BIN,
            "--model",
            self.cli_model,
            "--disable-slash-commands",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--settings",
            DENY_ALL_SETTINGS,
            "--print-timeout",
            f"{CALL_TIMEOUT_SEC}s",
        ]
        full_prompt = f"{HARNESS_OVERRIDE}\n\n# System Instructions\n{system}\n\n{prompt}"
        payload = (
            json.dumps({"event": "user", "message": {"content": full_prompt}}) + "\n"
        ).encode()

        failures = 0
        waited_since = None
        while True:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(EMPTY_CWD),
                env=env,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(payload), CALL_TIMEOUT_SEC + 30)
            except TimeoutError:
                proc.kill()
                await proc.wait()
                self.usage["call_timeouts"] += 1
                self._consec_timeouts += 1
                if self._consec_timeouts >= 4:
                    raise HarnessError("agy CLI timed out repeatedly") from None
                return TIMEOUT_REPLY

            out_text = out.decode(errors="replace")
            err_text = err.decode(errors="replace")
            res = None
            tool_attempts_this_call = 0
            for line in out_text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                ev = obj.get("event")
                if ev == "step_update":
                    su = obj.get("step_update") or {}
                    if su.get("step_type") == "tool" and su.get("state") == "DONE":
                        tool_attempts_this_call += 1
                elif ev == "result":
                    res = obj.get("result")

            if res is not None and res.get("status") == "SUCCESS":
                self.usage["tool_attempts"] += tool_attempts_this_call
                self._consec_timeouts = 0
                u = res.get("usage") or {}
                in_total = int(u.get("input_tokens") or 0)
                cache_read = int(u.get("cache_read_tokens") or 0)
                self.usage["input"] += max(0, in_total - cache_read)
                self.usage["cache_read"] += cache_read
                self.usage["output"] += int(u.get("output_tokens") or 0)
                self.usage["thinking"] += int(u.get("thinking_tokens") or 0)
                self.usage["calls"] += 1
                self.usage["model_ids"].add(self.cli_model)
                return res.get("response") or ""

            msg = ""
            if res is not None:
                msg = str(res.get("error") or res.get("status") or "")
            if not msg:
                msg = (out_text + "\n" + err_text).strip()[-600:]

            if LIMIT_RE.search(msg):
                weekly_rem, _ = await check_gemini_quota()
                if weekly_rem is not None and weekly_rem <= self.stop_weekly_remaining:
                    raise QuotaStopError(
                        f"weekly quota threshold reached: {weekly_rem * 100:.1f}% remaining"
                    )
                if waited_since is None:
                    waited_since = time.time()
                self.logger.warning("agy usage limit, sleeping: %s", msg[:200])
                if time.time() - waited_since > MAX_LIMIT_WAIT:
                    raise HarnessError("usage limit wait exceeded: " + msg[:200])
                t = time.time()
                await asyncio.sleep(LIMIT_POLL_SEC)
                self.paused_sec += time.time() - t
                continue

            failures += 1
            self.logger.warning("agy CLI error: %s", msg[:300])
            if failures >= 4:
                raise HarnessError("agy CLI error: " + msg[:200])
            await asyncio.sleep(20 * failures)

    # ------------------------------------------------------------ helpers
    def _clip(self, text: str) -> str:
        if self.use_truncate:
            head, tail = 2000, 2000
        else:
            head, tail = 30000, 30000  # hard safety cap only
        if len(text) <= head + tail:
            return text
        return (
            text[:head]
            + f"\n\n[... {len(text) - head - tail} characters omitted ...]\n\n"
            + text[-tail:]
        )

    @staticmethod
    def _extract(reply: str):
        blocks = re.findall(r"```(?:bash|sh|shell)?\s*\n(.*?)```", reply, re.S)
        if blocks:
            return "cmd", blocks[-1]
        if re.search(r"^\s*DONE\s*$", reply, re.M):
            return "done", None
        return "none", None

    def _render(self, instruction, plan, turns, notes):
        parts = [f"# Task\n{instruction.strip()}"]
        if plan:
            parts.append(f"# Your plan\n{plan.strip()}")
        shown = turns
        if self.window > 0 and len(turns) > self.window:
            shown = turns[-self.window :]
            parts.append(f"# History\n[{len(turns) - self.window} earlier turns omitted]")
        elif turns:
            parts.append("# History")
        for t in shown:
            parts.append(
                f"## Turn {t['i']}\nYou said:\n{t['reply'].strip()}\n\nResult:\n{t['obs']}"
            )
        for n in notes:
            parts.append(n)
        parts.append("# Your turn\nReply with reasoning and one ```bash block, or DONE.")
        return "\n\n".join(parts)

    # ---------------------------------------------------------------- loop
    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        t0 = time.time()
        traj, turns, notes = [], [], []
        stop_reason = "max_turns"
        error = None
        caught = None
        try:
            await self._loop(instruction, environment, t0, traj, turns, notes)
            stop_reason = self._stop_reason
        except QuotaStopError as e:
            stop_reason, error, caught = "quota_stop", str(e), e
        except HarnessError as e:
            stop_reason, error, caught = "harness_error", str(e), e
        finally:
            self._write(context, t0, stop_reason, error, traj, turns)
        if caught is not None:
            raise caught

    async def _loop(self, instruction, environment, t0, traj, turns, notes):
        self._stop_reason = "max_turns"
        system = BASE_SYSTEM + (TIPS if self.use_tips else "")
        plan = None
        if self.use_plan:
            plan = await self._call(system, f"# Task\n{instruction.strip()}\n\n{PLAN_PROMPT}")
            if plan == TIMEOUT_REPLY:
                plan = None
            traj.append({"type": "plan", "text": plan})

        verified = not self.use_verify
        for i in range(1, self.max_turns + 1):
            if time.time() - t0 - self.paused_sec > self.wall_sec:
                self._stop_reason = "wall_clock"
                break
            reply = await self._call(system, self._render(instruction, plan, turns, notes))
            notes.clear()
            kind, cmd = self._extract(reply)
            if kind == "done":
                if not verified:
                    verified = True
                    turns.append({"i": i, "reply": reply, "obs": "(verification requested)"})
                    notes[:] = [f"# Harness\n{VERIFY_PROMPT}"]
                    traj.append({"type": "turn", "i": i, "reply": reply, "verify_gate": True})
                    continue
                self._stop_reason = "done"
                traj.append({"type": "turn", "i": i, "reply": reply, "done": True})
                break
            if kind == "none":
                obs = "(no ```bash block found; reply with one code block, or DONE)"
                turns.append({"i": i, "reply": reply, "obs": obs})
                traj.append({"type": "turn", "i": i, "reply": reply, "obs": obs})
                continue
            try:
                r = await environment.exec(
                    f"bash -lc {shlex.quote(cmd)}",
                    timeout_sec=self.cmd_timeout,
                )
                raw = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
                obs = f"exit code {r.return_code}\n{self._clip(raw)}"
            except Exception as e:  # timeouts etc.
                obs = f"(command failed: {type(e).__name__}: {str(e)[:500]})"
            turns.append({"i": i, "reply": reply, "obs": obs})
            traj.append({"type": "turn", "i": i, "reply": reply, "cmd": cmd, "obs": obs})

    def _write(self, context, t0, stop_reason, error, traj, turns):
        u = dict(self.usage, model_ids=sorted(self.usage["model_ids"]))
        summary = {
            "stop_reason": stop_reason,
            "error": error,
            "turns": len(turns),
            "wall_sec": time.time() - t0 - self.paused_sec,
            "paused_sec": self.paused_sec,
            "config": {
                "model": self.cli_model,
                "tips": self.use_tips,
                "plan": self.use_plan,
                "truncate": self.use_truncate,
                "verify": self.use_verify,
                "window": self.window,
                "max_turns": self.max_turns,
            },
            "usage": u,
        }
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        (self.logs_dir / "trajectory.json").write_text(
            json.dumps({"summary": summary, "traj": traj}, indent=1)
        )
        context.n_input_tokens = u["input"] + u["cache_read"] + u["cache_write"]
        context.n_cache_tokens = u["cache_read"]
        context.n_output_tokens = u["output"]
        context.cost_usd = u["cost_usd"]
        context.metadata = summary
