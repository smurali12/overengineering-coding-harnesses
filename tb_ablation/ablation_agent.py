"""Minimal ablatable terminal agent for Harbor / Terminal-Bench.

The model is called through the `claude -p` CLI (subscription billing, no API key),
with every built-in tool disabled. The harness owns the loop: each turn the model
returns one ```bash block, which runs in the task container via environment.exec.

Harness components that can be switched off with --ak:
  tips=false      general-purpose system-prompt guidance (exploration, testing, etc.)
  plan=false      separate up-front planning call whose plan stays in context
  truncate=false  head+tail truncation of command output (a 60k hard cap still applies)
  verify=false    the one-time "check your work first" gate when the model says DONE
  window=N        keep only the last N turns of history (0 = keep all)
Other knobs: model=haiku|sonnet, max_turns, wall_sec, cmd_timeout,
  system=minimal  one-sentence system prompt and no per-turn instruction (the "none" config).
  system=short    a 3-sentence prompt with the loop essentials, no per-turn instruction (the "short" config).
  labels=false    no prompt labels or exit-code line: task, then each reply and its raw output, in order.
  nudges=false    no harness notes on a missing code block, a timed-out reply or an over-long reply.
  env AGENT_CWD   folder the CLI runs in (it is reported to the model), e.g. a neutral /tmp/workspace.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import time
from pathlib import Path

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

# Folder the claude CLI runs in. The CLI reports it to the model, so a neutral path can be set
# with AGENT_CWD to avoid exposing the host project path.
EMPTY_CWD = Path(os.environ.get("AGENT_CWD") or Path(__file__).resolve().parent / ".empty_cwd")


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

MIN_SYSTEM = (
    "Reply with one ```bash block to run a command in the task's container, or DONE when finished."
)

SHORT_SYSTEM = (
    "Each turn: brief reasoning, then exactly one ```bash block. Only that block runs, "
    "in a fresh shell (cd/variables don't persist), and you'll see its output. "
    "Reply DONE when finished."
)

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
    r"usage limit|hit your limit|limit reached|resets? (at|in)|rate.?limit|429|overloaded|529|too many requests|out of (extra )?usage|weekly limit|5-hour",
    re.I,
)
SAFEGUARD_RE = re.compile(r"safeguard|acceptable use|/legal/aup", re.I)
LIMIT_POLL_SEC = 600
MAX_OUTPUT_TOKENS = 16000
CALL_TIMEOUT_SEC = 420
TIMEOUT_REPLY = (
    "(harness: your previous reply took too long and was discarded. Do not simulate tool "
    "calls or their results; reply concisely with one ```bash block.)"
)
OUTPUT_CAP_REPLY = (
    "(harness: your previous reply exceeded the output token limit and was discarded. "
    "Do not simulate tool calls or their results; reply concisely with one ```bash block.)"
)
MAX_LIMIT_WAIT = 7 * 3600


class HarnessError(RuntimeError):
    pass


class AblationAgent(BaseAgent):
    def __init__(
        self,
        *args,
        model="haiku",
        tips=None,
        plan=None,
        truncate=None,
        verify=None,
        window=0,
        max_turns=30,
        wall_sec=1500,
        cmd_timeout=180,
        system="base",
        labels=None,
        nudges=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.cli_model = str(model)
        self.use_tips = _bool(tips, True)
        self.use_plan = _bool(plan, True)
        self.use_truncate = _bool(truncate, True)
        self.use_verify = _bool(verify, True)
        self.window = int(window)
        self.system_kind = str(system)  # base | minimal | short
        self.use_labels = _bool(
            labels, True
        )  # "# Task", "## Turn N", "You said:", "Result:", "exit code N"
        self.use_nudges = _bool(
            nudges, True
        )  # one-line harness notes on no-block / timeout / output cap
        self.minimal = self.system_kind in ("minimal", "short")  # no per-turn instruction line
        self.max_turns = int(max_turns)
        self.wall_sec = float(wall_sec)
        self.cmd_timeout = int(cmd_timeout)
        self.usage = {
            "input": 0,
            "cache_read": 0,
            "cache_write": 0,
            "output": 0,
            "cost_usd": 0.0,
            "calls": 0,
            "model_ids": set(),
            "safeguard_flags": 0,
            "output_cap_hits": 0,
            "call_timeouts": 0,
        }
        self._consec_timeouts = 0
        self.paused_sec = 0.0

    @staticmethod
    def name() -> str:
        return "ablation-agent"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        EMPTY_CWD.mkdir(exist_ok=True)

    # ---------------------------------------------------------------- model
    async def _call(self, system: str, prompt: str) -> str:
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        # Cap runaway replies (seen: Sonnet 4.6 fabricating whole tool-call sessions in text).
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(MAX_OUTPUT_TOKENS)
        cmd = [
            "claude",
            "-p",
            "--model",
            self.cli_model,
            "--tools",
            "",
            "--system-prompt",
            system,
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format",
            "json",
        ]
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
                out, err = await asyncio.wait_for(
                    proc.communicate(prompt.encode()), CALL_TIMEOUT_SEC
                )
            except TimeoutError:
                proc.kill()
                self.usage["call_timeouts"] += 1
                self._consec_timeouts += 1
                if self._consec_timeouts >= 4:
                    raise HarnessError("claude CLI timed out repeatedly") from None
                return TIMEOUT_REPLY if self.use_nudges else ""  # runaway generation: a wasted turn
            text = out.decode(errors="replace")
            try:
                d = json.loads(text)
                res_ = str(d.get("result") or "")
                msg = res_ if d.get("is_error") else None
                if (
                    msg is None
                    and len(res_) < 300
                    and re.search(r"hit your .{0,20}limit", res_, re.I)
                ):
                    msg = res_  # limit notice delivered as a normal "success" result
            except Exception:
                d, msg = None, (text + err.decode(errors="replace"))[-600:]
            if msg is None:
                break
            if re.search(r"output token maximum", msg, re.I):
                self.usage["output_cap_hits"] += 1
                return OUTPUT_CAP_REPLY if self.use_nudges else ""
            if SAFEGUARD_RE.search(msg):
                self.usage["safeguard_flags"] += 1
                failures += 1
                self.logger.warning("claude CLI safeguard flag: %s", msg[:200])
                if failures >= 3:
                    raise HarnessError("safeguard flag: " + msg[:200])
                await asyncio.sleep(15)
                continue
            if LIMIT_RE.search(msg):
                # Usage/rate limit: wait it out (not counted against wall_sec).
                if waited_since is None:
                    waited_since = time.time()
                self.logger.warning("usage limit, sleeping: %s", msg[:200])
                if time.time() - waited_since > MAX_LIMIT_WAIT:
                    raise HarnessError("usage limit wait exceeded: " + msg[:200])
                t = time.time()
                await asyncio.sleep(LIMIT_POLL_SEC)
                self.paused_sec += time.time() - t
                continue
            failures += 1
            self.logger.warning("claude CLI error: %s", msg[:300])
            if failures >= 4:
                raise HarnessError("claude CLI error: " + msg[:200])
            await asyncio.sleep(20 * failures)
        self._consec_timeouts = 0
        u = d.get("usage") or {}
        self.usage["input"] += u.get("input_tokens", 0)
        self.usage["cache_read"] += u.get("cache_read_input_tokens", 0)
        self.usage["cache_write"] += u.get("cache_creation_input_tokens", 0)
        self.usage["output"] += u.get("output_tokens", 0)
        self.usage["cost_usd"] += d.get("total_cost_usd") or 0.0
        self.usage["calls"] += 1
        self.usage["model_ids"].update((d.get("modelUsage") or {}).keys())
        return d.get("result") or ""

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
        if not self.use_labels:
            shown = turns[-self.window :] if self.window > 0 else turns
            parts = [instruction.strip()]
            for t in shown:
                parts.append(t["reply"].strip())
                if t["obs"]:
                    parts.append(t["obs"])
            parts += list(notes)
            if not self.minimal:
                parts.append("Reply with reasoning and one ```bash block, or DONE.")
            return "\n\n".join(parts)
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
        if not self.minimal:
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
        try:
            await self._loop(instruction, environment, t0, traj, turns, notes)
            stop_reason = self._stop_reason
        except HarnessError as e:
            stop_reason, error = "harness_error", str(e)
        finally:
            self._write(context, t0, stop_reason, error, traj, turns)
        if error:
            raise HarnessError(error)

    async def _loop(self, instruction, environment, t0, traj, turns, notes):
        self._stop_reason = "max_turns"
        system = {"minimal": MIN_SYSTEM, "short": SHORT_SYSTEM}.get(
            self.system_kind, BASE_SYSTEM + (TIPS if self.use_tips else "")
        )
        plan = None
        if self.use_plan:
            plan = await self._call(system, f"# Task\n{instruction.strip()}\n\n{PLAN_PROMPT}")
            if plan in (OUTPUT_CAP_REPLY, TIMEOUT_REPLY, ""):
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
                obs = (
                    "(no ```bash block found; reply with one code block, or DONE)"
                    if self.use_nudges
                    else ""
                )
                turns.append({"i": i, "reply": reply, "obs": obs})
                traj.append({"type": "turn", "i": i, "reply": reply, "obs": obs})
                continue
            try:
                r = await environment.exec(
                    f"bash -lc {shlex.quote(cmd)}", timeout_sec=self.cmd_timeout
                )
                raw = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
                obs = (f"exit code {r.return_code}\n" if self.use_labels else "") + self._clip(raw)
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
                "system": self.system_kind,
                "labels": self.use_labels,
                "nudges": self.use_nudges,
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
