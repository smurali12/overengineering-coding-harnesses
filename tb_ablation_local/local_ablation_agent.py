#!/usr/bin/env python3
"""Local Open-Weight Ablation Agent (faithful port of tb_ablation/ablation_agent.py).

Supports three harness configurations:
  - full: BASE_SYSTEM + TIPS, plan=True, truncate=True (2000+2000), verify=True, labels=True, nudges=True
  - bare: BASE_SYSTEM,        plan=False, truncate=True (2000+2000), verify=False, labels=True, nudges=True
  - none: MIN_SYSTEM,         plan=False, truncate=False (12000+12000), verify=False, labels=False, nudges=False
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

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

CONFIG_PRESETS = {
    "full": {
        "system": "base",
        "tips": True,
        "plan": True,
        "truncate": True,
        "verify": True,
        "labels": True,
        "nudges": True,
    },
    "bare": {
        "system": "base",
        "tips": False,
        "plan": False,
        "truncate": True,
        "verify": False,
        "labels": True,
        "nudges": True,
    },
    "none": {
        "system": "minimal",
        "tips": False,
        "plan": False,
        "truncate": False,
        "verify": False,
        "labels": False,
        "nudges": False,
    },
}

IMAGE = "tb-local-eval:latest"
CTX_LIMIT = 8192
MAX_GEN_TOKENS = 1536
SAFE_PROMPT_TOKENS = CTX_LIMIT - MAX_GEN_TOKENS - 512


class LocalAblationRunner:
    def __init__(
        self,
        model_name: str,
        era: str,
        config_name: str,
        task_dir: Path,
        job_dir: Path,
        server_url: str = "http://127.0.0.1:8080/v1/chat/completions",
        max_turns: int = 15,
        wall_sec: float | None = None,
        cmd_timeout: int = 30,
        merge_system_for_mistral: bool = False,
    ):
        self.model_name = model_name
        self.era = era
        self.config_name = config_name
        cfg = CONFIG_PRESETS[config_name]
        self.system_kind = cfg["system"]
        self.use_tips = cfg["tips"]
        self.use_plan = cfg["plan"]
        self.use_truncate = cfg["truncate"]
        self.use_verify = cfg["verify"]
        self.use_labels = cfg["labels"]
        self.use_nudges = cfg["nudges"]
        self.minimal = self.system_kind == "minimal"

        self.task_dir = Path(task_dir)
        self.task_name = self.task_dir.name
        self.job_dir = Path(job_dir)
        self.server_url = server_url
        self.max_turns = max_turns
        self.wall_sec = None if (wall_sec is None or wall_sec <= 0) else float(wall_sec)
        self.cmd_timeout = cmd_timeout
        self.merge_system_for_mistral = merge_system_for_mistral

        self.usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_chars": 0,
            "cache_n_total": 0,
            "calls": 0,
            "call_timeouts": 0,
            "empty_content_after_reasoning": 0,
            "multi_block_turns": 0,
            "ctx_trimmed_turns": 0,
            "ctx_overflow_events": 0,
        }

    def _clip(self, text: str) -> str:
        if self.use_truncate:
            head, tail = 2000, 2000
        else:
            head, tail = 12000, 12000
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
        if len(blocks) > 1:
            return "multi", blocks[-1], len(blocks)
        if len(blocks) == 1:
            return "cmd", blocks[0], 1
        if re.search(r"^\s*DONE\s*$", reply, re.M):
            return "done", None, 0
        return "none", None, 0

    def _render(self, instruction: str, plan: str | None, turns: list[dict], notes: list[str]) -> str:
        if not self.use_labels:
            parts = [instruction.strip()]
            for t in turns:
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
        if turns:
            parts.append("# History")
        for t in turns:
            parts.append(
                f"## Turn {t['i']}\nYou said:\n{t['reply'].strip()}\n\nResult:\n{t['obs']}"
            )
        for n in notes:
            parts.append(n)
        if not self.minimal:
            parts.append("# Your turn\nReply with reasoning and one ```bash block, or DONE.")
        return "\n\n".join(parts)

    def _render_fitted(
        self, system: str, instruction: str, plan: str | None, turns: list[dict], notes: list[str]
    ) -> str:
        shown = list(turns)
        prompt = self._render(instruction, plan, shown, notes)
        # Conservative char->token estimate (~3.0 chars/tok for code/logs)
        while len(shown) > 1 and (len(system) + len(prompt)) / 3.0 > SAFE_PROMPT_TOKENS:
            shown.pop(0)
            self.usage["ctx_trimmed_turns"] += 1
            prompt = self._render(instruction, plan, shown, notes)
        return prompt

    def _call_llm(self, system: str, prompt: str) -> dict:
        if self.merge_system_for_mistral:
            messages = [{"role": "user", "content": f"{system}\n\n{prompt}"}]
        else:
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ]
        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.3,
            "top_p": 0.95,
            "seed": 42,
            "max_tokens": MAX_GEN_TOKENS,
        }
        req = urllib.request.Request(
            self.server_url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 400 and ("context" in body.lower() or "exceed" in body.lower()):
                self.usage["ctx_overflow_events"] += 1
                raise RuntimeError(f"CTX_OVERFLOW: {body[:300]}") from e
            raise RuntimeError(f"HTTP_{e.code}: {body[:300]}") from e
        except TimeoutError:
            self.usage["call_timeouts"] += 1
            return {
                "content": "",
                "reasoning_content": "",
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_n": 0,
                "gen_tok_s": 0.0,
                "call_sec": round(time.time() - t0, 2),
                "timed_out": True,
            }

        dt = time.time() - t0
        choice = data["choices"][0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or ""
        u = data.get("usage") or {}
        tim = data.get("timings") or {}

        self.usage["prompt_tokens"] += u.get("prompt_tokens", 0)
        self.usage["completion_tokens"] += u.get("completion_tokens", 0)
        self.usage["reasoning_chars"] += len(reasoning)
        self.usage["cache_n_total"] += tim.get("cache_n", 0) or 0
        self.usage["calls"] += 1
        if reasoning and not content.strip():
            self.usage["empty_content_after_reasoning"] += 1

        return {
            "content": content,
            "reasoning_content": reasoning,
            "prompt_tokens": u.get("prompt_tokens", 0),
            "completion_tokens": u.get("completion_tokens", 0),
            "cache_n": tim.get("cache_n", 0) or 0,
            "gen_tok_s": round(tim.get("predicted_per_second") or 0.0, 2),
            "call_sec": round(dt, 2),
            "finish_reason": choice.get("finish_reason"),
            "timed_out": False,
        }

    def _exec_in_container(self, cid: str, cmd: str) -> tuple[int, str]:
        try:
            r = subprocess.run(
                ["docker", "exec", cid, "bash", "-lc", cmd],
                capture_output=True,
                text=True,
                timeout=self.cmd_timeout,
            )
            raw = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
            return r.returncode, raw
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err = (e.stderr or b"").decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            return -1, f"(command timed out after {self.cmd_timeout}s)\n{out}\n{err}".strip()

    def _verify_outputs(self, cid: str) -> dict:
        manifest_p = self.task_dir / "readonly_manifest.json"
        manifest = json.loads(manifest_p.read_text()) if manifest_p.exists() else {}
        ro_bad = []
        for rel, exp_hash in manifest.items():
            r = subprocess.run(
                ["docker", "exec", cid, "sha256sum", f"/app/{rel}"],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0 or not r.stdout.strip():
                ro_bad.append(f"{rel}: missing")
            elif r.stdout.strip().split()[0] != exp_hash:
                ro_bad.append(f"{rel}: modified")

        subprocess.run(["docker", "exec", cid, "mkdir", "-p", "/tests"], check=True)
        subprocess.run(
            ["docker", "cp", str(self.task_dir / "tests/test_outputs.py"), f"{cid}:/tests/test_outputs.py"],
            check=True,
        )
        r = subprocess.run(
            ["docker", "exec", cid, "pytest", "-v", "--tb=short", "/tests/test_outputs.py"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        out = r.stdout + "\n" + r.stderr
        passed_names = re.findall(r"test_outputs\.py::(\S+)\s+PASSED", out)
        failed_names = re.findall(r"test_outputs\.py::(\S+)\s+(?:FAILED|ERROR)", out)
        passed = len(passed_names)
        total = passed + len(failed_names)
        if total == 0:
            total = 8
        frac = passed / total if total else 0.0
        reward = 1.0 if (passed == total and total > 0 and len(ro_bad) == 0) else 0.0
        return {
            "passed": passed,
            "total": total,
            "frac": round(frac, 4),
            "reward": reward,
            "readonly_ok": len(ro_bad) == 0,
            "readonly_violations": ro_bad,
            "passed_tests": passed_names,
            "failed_tests": failed_names,
            "pytest_output": out[-3000:],
        }

    def run(self) -> dict:
        self.job_dir.mkdir(parents=True, exist_ok=True)
        instruction = (self.task_dir / "instruction.md").read_text(encoding="utf-8")
        ws_dir = self.task_dir / "workspace"

        cid = f"tbeval_{uuid.uuid4().hex[:10]}"
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", cid, "--memory=2g", "--cpus=2", IMAGE, "sleep", "infinity"],
            check=True,
            stdout=subprocess.DEVNULL,
        )

        t0 = time.time()
        traj = []
        turns = []
        notes = []
        stop_reason = "max_turns"
        error = None
        verify_res = None

        try:
            subprocess.run(["docker", "cp", f"{ws_dir}/.", f"{cid}:/app/"], check=True)
            system = (
                MIN_SYSTEM
                if self.system_kind == "minimal"
                else BASE_SYSTEM + (TIPS if self.use_tips else "")
            )

            plan = None
            if self.use_plan:
                res_p = self._call_llm(system, f"# Task\n{instruction.strip()}\n\n{PLAN_PROMPT}")
                plan = res_p["content"].strip() or None
                traj.append({
                    "type": "plan",
                    "text": plan,
                    "reasoning_content": res_p["reasoning_content"],
                    "prompt_tokens": res_p["prompt_tokens"],
                    "completion_tokens": res_p["completion_tokens"],
                    "call_sec": res_p["call_sec"],
                })

            verified = not self.use_verify
            for i in range(1, self.max_turns + 1):
                if self.wall_sec is not None and (time.time() - t0 > self.wall_sec):
                    stop_reason = "wall_clock"
                    break

                prompt = self._render_fitted(system, instruction, plan, turns, notes)
                notes.clear()
                res = self._call_llm(system, prompt)
                reply = res["content"]

                if res["timed_out"]:
                    obs = "(call timed out)" if self.use_nudges else ""
                    turns.append({"i": i, "reply": reply, "obs": obs})
                    traj.append({"type": "turn", "i": i, "timed_out": True, "obs": obs})
                    continue

                kind, cmd, n_blocks = self._extract(reply)
                if kind == "done":
                    if not verified:
                        verified = True
                        obs = "(verification requested)"
                        turns.append({"i": i, "reply": reply, "obs": obs})
                        notes[:] = [f"# Harness\n{VERIFY_PROMPT}"]
                        traj.append({
                            "type": "turn",
                            "i": i,
                            "reply": reply,
                            "reasoning_content": res["reasoning_content"],
                            "verify_gate": True,
                            "prompt_tokens": res["prompt_tokens"],
                            "completion_tokens": res["completion_tokens"],
                            "call_sec": res["call_sec"],
                        })
                        continue
                    stop_reason = "done"
                    turns.append({"i": i, "reply": reply, "obs": ""})
                    traj.append({
                        "type": "turn",
                        "i": i,
                        "reply": reply,
                        "reasoning_content": res["reasoning_content"],
                        "done": True,
                        "prompt_tokens": res["prompt_tokens"],
                        "completion_tokens": res["completion_tokens"],
                        "call_sec": res["call_sec"],
                    })
                    break

                if kind == "multi":
                    self.usage["multi_block_turns"] += 1
                    if self.use_nudges:
                        obs = (
                            f"(harness: you included {n_blocks} ```bash blocks, so nothing was executed; "
                            "reply with exactly ONE ```bash block per turn, or DONE)"
                        )
                        turns.append({"i": i, "reply": reply, "obs": obs})
                        traj.append({
                            "type": "turn",
                            "i": i,
                            "reply": reply,
                            "reasoning_content": res["reasoning_content"],
                            "kind": "multi_rejected",
                            "n_blocks": n_blocks,
                            "obs": obs,
                            "prompt_tokens": res["prompt_tokens"],
                            "completion_tokens": res["completion_tokens"],
                            "call_sec": res["call_sec"],
                        })
                        continue

                if kind == "none":
                    obs = (
                        "(no ```bash block found; reply with one code block, or DONE)"
                        if self.use_nudges
                        else ""
                    )
                    turns.append({"i": i, "reply": reply, "obs": obs})
                    traj.append({
                        "type": "turn",
                        "i": i,
                        "reply": reply,
                        "reasoning_content": res["reasoning_content"],
                        "kind": "none",
                        "obs": obs,
                        "prompt_tokens": res["prompt_tokens"],
                        "completion_tokens": res["completion_tokens"],
                        "call_sec": res["call_sec"],
                    })
                    continue

                rc, raw = self._exec_in_container(cid, cmd)
                clipped = self._clip(raw)
                obs = (f"exit code {rc}\n" if self.use_labels else "") + clipped
                turns.append({"i": i, "reply": reply, "obs": obs})
                traj.append({
                    "type": "turn",
                    "i": i,
                    "reply": reply,
                    "reasoning_content": res["reasoning_content"],
                    "kind": "cmd",
                    "n_blocks": n_blocks,
                    "cmd": cmd,
                    "return_code": rc,
                    "raw_len": len(raw),
                    "obs": obs,
                    "prompt_tokens": res["prompt_tokens"],
                    "completion_tokens": res["completion_tokens"],
                    "cache_n": res["cache_n"],
                    "gen_tok_s": res["gen_tok_s"],
                    "call_sec": res["call_sec"],
                })

            verify_res = self._verify_outputs(cid)
        except Exception as e:
            stop_reason = "error"
            error = f"{type(e).__name__}: {e}"
            try:
                verify_res = self._verify_outputs(cid)
            except Exception:
                verify_res = {"passed": 0, "total": 8, "frac": 0.0, "reward": 0.0, "readonly_ok": False}
        finally:
            subprocess.run(["docker", "rm", "-f", cid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        wall_sec = round(time.time() - t0, 2)
        summary = {
            "model": self.model_name,
            "era": self.era,
            "config": self.config_name,
            "task": self.task_name,
            "stop_reason": stop_reason,
            "error": error,
            "turns": len(turns),
            "wall_sec": wall_sec,
            "usage": self.usage,
            "verify": verify_res,
        }
        (self.job_dir / "trajectory.json").write_text(
            json.dumps({"summary": summary, "traj": traj}, indent=2),
            encoding="utf-8",
        )
        result_obj = {
            "model": self.model_name,
            "era": self.era,
            "config": self.config_name,
            "task": self.task_name,
            "stop_reason": stop_reason,
            "error": error,
            "turns": len(turns),
            "wall_sec": wall_sec,
            "usage": self.usage,
            **(verify_res or {}),
        }
        (self.job_dir / "result.json").write_text(
            json.dumps(result_obj, indent=2),
            encoding="utf-8",
        )
        return result_obj
