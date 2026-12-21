"""Codex text adapter. All prompts, shell execution and turn mechanics use the shared agent."""

import asyncio
import json
import os
import re
from pathlib import Path

from tb_ablation.ablation_agent import CALL_TIMEOUT_SEC, AblationAgent, HarnessError
from tb_ablation_gemini.gemini_ablation_agent import HARNESS_OVERRIDE

LIMIT = re.compile(
    r"usage limit|hit your limit|rate.?limit|\b429\b|too many requests|quota|weekly limit|5-hour",
    re.I,
)


class QuotaStopError(HarnessError):
    pass


class CodexAblationAgent(AblationAgent):
    @staticmethod
    def name():
        return "codex-ablation-agent"

    async def setup(self, environment):
        self.cwd = Path(os.environ["AGENT_CWD"])
        self.cwd.mkdir(parents=True, exist_ok=True)
        if any(self.cwd.iterdir()):
            raise HarnessError("AGENT_CWD must be empty")
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.usage.update(tool_attempts=0, thinking=0, reasoning_in_output=0)

    async def _call(self, system, prompt):
        text = f"{HARNESS_OVERRIDE}\n\n# System Instructions\n{system}\n\n{prompt}"
        env = os.environ.copy()
        for key in ("OPENAI_API_KEY", "TASKS_DIR", "PYTHONPATH", "OLDPWD", "PWD"):
            env.pop(key, None)
        proc = await asyncio.create_subprocess_exec(
            "codex",
            "exec",
            "--ignore-user-config",
            "--ephemeral",
            "--skip-git-repo-check",
            "--json",
            "-m",
            self.cli_model,
            "--sandbox",
            "read-only",
            "--disable",
            "shell_tool",
            "--disable",
            "unified_exec",
            "-c",
            'model_reasoning_effort="high"',
            "-c",
            'web_search="disabled"',
            "-c",
            'approval_policy="never"',
            "-",
            cwd=self.cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(text.encode()), CALL_TIMEOUT_SEC)
        except (TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            self.usage["call_timeouts"] += 1
            raise HarnessError("Codex call timeout") from exc
        reply, usage, errors, attempts = "", None, [], set()
        for line in out.splitlines():
            event = json.loads(line)
            kind = event["type"]
            if kind == "turn.completed":
                usage = event["usage"]
                with (self.logs_dir / "usage.jsonl").open("a") as f:
                    print(json.dumps(event), file=f)
            elif kind in ("error", "turn.failed"):
                errors.append(str(event.get("error", event.get("message", ""))))
            elif kind.startswith("item."):
                item = event["item"]
                if item["type"] == "agent_message":
                    if kind == "item.completed" and item.get("phase") != "commentary":
                        reply = item["text"]
                elif item["type"] not in ("reasoning", "todo_list"):
                    attempts.add(item.get("id", item["type"]))
        u = self.usage
        u["tool_attempts"] += len(attempts)
        if usage:
            cached = usage.get("cached_input_tokens", 0)
            written = usage.get("cache_write_input_tokens", 0)
            if cached + written > usage["input_tokens"]:
                raise HarnessError("Unexpected cache accounting")
            u["input"] += usage["input_tokens"] - cached - written
            u["cache_read"] += cached
            u["cache_write"] += written
            u["output"] += usage["output_tokens"]
            u["reasoning_in_output"] += usage.get("reasoning_output_tokens", 0)
            u["calls"] += 1
            u["model_ids"].add(self.cli_model)
        if attempts:
            raise HarnessError("Built-in tool attempt")
        if proc.returncode or not usage or not reply.strip():
            msg = " ".join(errors) or err.decode(errors="replace")[-600:]
            if LIMIT.search(msg):
                raise QuotaStopError("quota: " + msg[:300])
            raise HarnessError("Codex response failed: " + msg[:300])
        return reply
