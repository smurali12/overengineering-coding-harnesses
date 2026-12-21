"""Codex text provider for the original ResearchEval Claude harness."""
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack, nullcontext
from pathlib import Path
import tempfile
import time

from .historical_agent import (
    AblationAgent, CALL_TIMEOUT_SEC, HarnessError, TIMEOUT_REPLY,
)

from .harbor_lifecycle import CREDENTIAL_ISOLATION, HIDDEN_VERIFIER, prepare_agent_logs
from .protocol import AppServer, AuthenticationError, ProtocolError, discover, validate_model
from .quota import QuotaReadError, quota_state, read_quota_with_retry
from .rollout import append, usage_error
from .runner import checkpoint

from .replication_config import PRESETS
from .horizon import ActiveBudget
from .snapshots import Snapshots

VISIBLE_ITEMS = {"userMessage", "agentMessage", "reasoning"}
USAGE = {"inputTokens": "input", "cachedInputTokens": "cache_read",
         "cacheWriteInputTokens": "cache_write", "outputTokens": "output",
         "reasoningOutputTokens": "reasoning"}


class QuotaStop(HarnessError):
    pass


async def require_quota(server, log, wait=lambda seconds: None):
    quota = await read_quota_with_retry(server, lambda event: append(log, event), wait)
    append(log, {"quota": quota})
    state, reset = quota_state(quota)
    if state != "ready":
        if state == "paused":
            raise QuotaStop(f"Subscription quota {state}; reset={reset}")
        raise QuotaReadError(f"quota_{state}")


async def text_response(server, model, effort, cwd, system, prompt, log, observation):
    """Use a fresh thread for one external call. No Harbor object crosses this boundary."""
    params = {
        "model": model, "modelProvider": "openai", "allowProviderModelFallback": False,
        "serviceTier": "default", "baseInstructions": system, "developerInstructions": "",
        "approvalPolicy": "never", "sandbox": "read-only", "cwd": str(cwd),
        "environments": [], "runtimeWorkspaceRoots": [], "dynamicTools": [], "ephemeral": True,
        "config": {"model_reasoning_effort": effort},
    }
    append(log, {"method": "thread/start", "params": params})
    resolved = await server.call("thread/start", params)
    append(log, {"thread_start_result": resolved})
    observed = resolved["thread"]
    observation["identity"] = {key: resolved.get(key) for key in ("model", "modelProvider", "reasoningEffort")}
    if observation["identity"] != {"model": model, "modelProvider": "openai", "reasoningEffort": effort}:
        raise ProtocolError("Unexpected Codex model, provider or effort")
    if resolved.get("instructionSources") or observed.get("environments") != []:
        raise ProtocolError("Codex thread has instructions from disk or an execution environment")
    thread_id = observed["id"]
    mcp = await server.call("mcpServerStatus/list", {"threadId": thread_id, "detail": "toolsAndAuthOnly"})
    if any(event.get("method") == "mcpServer/startupStatus/updated" for event in server.events):
        for event in server.events:
            append(log, {"event": event})
        raise ProtocolError("Unexpected MCP startup before the Codex text-only turn")
    append(log, {"mcp_inventory_empty": mcp.get("data") == [] and not mcp.get("nextCursor")})
    if mcp.get("data") != [] or mcp.get("nextCursor"):
        raise ProtocolError("MCP servers are configured in the Codex text-only session")
    params = {
        "threadId": thread_id, "model": model, "effort": effort, "environments": [],
        "input": [{"type": "text", "text": prompt}], "serviceTier": "default",
    }
    append(log, {"method": "turn/start", "params": params})
    reply = await server.call("turn/start", params)
    append(log, {"turn_start_result": reply})
    turn_id = reply["turn"]["id"]
    final_text = None
    while True:
        event = server.events.pop(0) if server.events else await server.receive()
        append(log, {"event": event})
        method, data = event.get("method"), event.get("params") or {}
        if method == "mcpServer/startupStatus/updated":
            raise ProtocolError("Unexpected MCP startup in the Codex text-only session")
        if method in {"model/rerouted", "model/changed"}:
            raise ProtocolError("Codex reported a model change")
        if "id" in event and method:
            raise ProtocolError(f"Unexpected Codex server request: {method}")
        if method == "thread/tokenUsage/updated" and data.get("threadId") == thread_id:
            observation["usage"] = data.get("tokenUsage")
        if method == "error" and usage_error(data.get("error")):
            raise QuotaStop("Subscription exhausted during Codex turn")
        if data.get("threadId") not in (None, thread_id):
            raise ProtocolError("Unexpected Codex thread event")
        if method in {"item/started", "item/completed"}:
            item = data["item"]
            if item["type"] == "sleep":
                observation["blocked_native_item"] = {
                    "type": "sleep", "id": item.get("id"), "duration_ms": item.get("durationMs"),
                    "started_at_ms": item.get("startedAtMs"), "completed_at_ms": item.get("completedAtMs"),
                }
            if item["type"] not in VISIBLE_ITEMS:
                raise ProtocolError(f"Unexpected Codex item in text-only mode: {item['type']}")
            if (method == "item/completed" and item["type"] == "agentMessage"
                and item.get("phase") in (None, "final_answer")):
                final_text = item["text"]
        if method == "turn/completed":
            turn = data["turn"]
            if turn["id"] != turn_id:
                raise ProtocolError("Unexpected Codex turn completion")
            if usage_error(turn.get("error")):
                raise QuotaStop("Subscription exhausted during Codex turn")
            if turn["status"] != "completed" or final_text is None:
                raise HarnessError("Codex turn did not produce a completed text answer")
            return final_text


class RecordedEnvironment:
    """Record raw execution outcomes while ResearchEval renders observations unchanged."""

    def __init__(self, environment, log):
        self.environment = environment
        self.log = log
        self.interrupted_command = False

    async def exec(self, command, **kwargs):
        append(self.log, {"command": command, "options": kwargs})
        try:
            result = await self.environment.exec(command, **kwargs)
        except asyncio.CancelledError:
            self.interrupted_command = True
            append(self.log, {"failure": "command_interrupted"})
            raise
        except Exception as error:
            append(self.log, {"failure": type(error).__name__, "detail": str(error)})
            raise
        append(self.log, {"stdout": result.stdout, "stderr": result.stderr, "return_code": result.return_code})
        return result


class CodexResearchEvalAgent(AblationAgent):
    def __init__(self, *, preset, effort, controller_home, attempt_dir, model_name, **kwargs):
        super().__init__(model=model_name, model_name=model_name, **PRESETS[preset], **kwargs)
        self.effort = effort
        self.home = controller_home
        self.directory = Path(attempt_dir)
        self.usage.update(reasoning=None, input_total=0, attempted_calls=0, missing_usage_calls=0)
        self.failure = None
        self.quota_retry_seconds = 0.0
        self.budget = None

    @staticmethod
    def name():
        return "codex-research-eval"

    async def setup(self, environment):
        await prepare_agent_logs(environment, self.environment_logs_dir)
        for command in (HIDDEN_VERIFIER, CREDENTIAL_ISOLATION):
            result = await environment.exec(command, timeout_sec=10)
            if result.return_code:
                raise ProtocolError("Harbor credential or verifier isolation probe failed")

    async def run(self, instruction, environment, context):
        if os.environ.get("STUDY_REVIEWED") != "1":
            raise ProtocolError("Benchmark inference requires a reviewed invocation")
        started = time.monotonic()
        outcome = {"status": "interrupted"}
        try:
            with tempfile.TemporaryDirectory(prefix="research-eval-codex-") as cwd:
                self.cwd = Path(cwd)
                await super().run(instruction, RecordedEnvironment(environment, self.directory / "terminal.jsonl"), context)
            outcome = {"status": "completed"}
        except asyncio.CancelledError:
            outcome = {"status": "interrupted"}
            raise
        except Exception as error:
            status = self.failure or ("protocol_error" if isinstance(error, ProtocolError)
                                      else "infrastructure_error")
            outcome = {"status": status, "error": str(error)}
            raise
        finally:
            outcome["agent_execution_seconds"] = time.monotonic() - started
            outcome["usage"] = {**self.usage, "model_ids": sorted(self.usage["model_ids"])}
            trajectory = self.logs_dir / "trajectory.json"
            if trajectory.exists():
                record = json.loads(trajectory.read_text())
                outcome["stop_reason"] = record["summary"]["stop_reason"]
                outcome["harness_wall_seconds"] = record["summary"]["wall_sec"]
                outcome["active_seconds"] = max(0, outcome["harness_wall_seconds"] - self.quota_retry_seconds)
                turns = record["traj"]
                outcome["tool_calls"] = sum("cmd" in item for item in turns)
                outcome["failed_tool_calls"] = sum(
                    "cmd" in item and not item["obs"].startswith("exit code 0\n") for item in turns
                )
                outcome["verification_gate"] = any(item.get("verify_gate") for item in turns)
                outcome["first_completion_intent"] = next(
                    (item["i"] for item in turns if item.get("verify_gate") or item.get("done")), None
                )
            if outcome["status"] != "completed":
                outcome["stop_reason"] = outcome["status"]
            if self.budget is not None:
                outcome.update(active_seconds=self.budget.active_seconds,
                               quota_seconds=self.budget.excluded["quota"],
                               snapshot_seconds=self.budget.excluded["snapshot"],
                               execution_policy=self.horizon)
            outcome["quota_retry_seconds"] = self.quota_retry_seconds
            checkpoint(self.directory / "agent-result.json", outcome)

    def _write(self, context, t0, stop_reason, error, traj, turns):
        pending = sys.exception()
        if isinstance(pending, asyncio.CancelledError):
            stop_reason = "interrupted"
        elif pending is not None or self.failure is not None:
            stop_reason = self.failure or (
                "protocol_error" if isinstance(pending, ProtocolError) else "infrastructure_error"
            )
            error = str(pending) if pending is not None else error
        super()._write(context, t0, stop_reason, error, traj, turns)

    def _quota_wait(self, seconds):
        self.quota_retry_seconds += seconds

    async def _call(self, system, prompt):
        self.usage["attempted_calls"] += 1
        log = self.directory / f"call-{self.usage['attempted_calls']:03d}.jsonl"
        observation = {}
        append(log, {"kind": "start", "system": system, "prompt": prompt})
        try:
            async with AsyncExitStack() as stack:
                server = await stack.enter_async_context(AppServer(self.home, text_only=True))
                async with asyncio.timeout(30):
                    validate_model(await discover(server), self.cli_model, self.effort)
                async with (self.budget.pause("quota") if self.budget is not None else nullcontext()):
                    await require_quota(server, log, self._quota_wait)
                try:
                    async with asyncio.timeout(CALL_TIMEOUT_SEC):
                        response = await text_response(
                            server, self.cli_model, self.effort, self.cwd, system, prompt, log, observation,
                        )
                except TimeoutError:
                    self.usage["call_timeouts"] += 1
                    self._consec_timeouts += 1
                    if self._consec_timeouts >= 4:
                        raise HarnessError("Codex text call timed out repeatedly")
                    return TIMEOUT_REPLY
            self._consec_timeouts = 0
            self.usage["calls"] += 1
            append(log, {"kind": "response", "text": response})
            return response
        except QuotaStop:
            self.failure = "quota_stop"
            raise
        except QuotaReadError as error:
            self.failure = error.status
            raise
        except AuthenticationError:
            self.failure = "authentication_error"
            raise
        except ProtocolError:
            self.failure = "protocol_error"
            raise
        except HarnessError:
            self.failure = "inference_error"
            raise
        finally:
            append(log, {"kind": "finish", **observation})
            if "identity" in observation and observation["identity"]["model"]:
                self.usage["model_ids"].add(observation["identity"]["model"])
            usage = (observation.get("usage") or {}).get("total")
            if usage is None:
                self.usage["missing_usage_calls"] += 1
            else:
                self.usage["input_total"] += usage.get("inputTokens", 0)
                for field, key in USAGE.items():
                    if field in usage:
                        value = usage[field]
                        if key == "input":
                            # Keep the inherited ResearchEval buckets disjoint.
                            value = max(0, value - usage.get("cachedInputTokens", 0)
                                        - usage.get("cacheWriteInputTokens", 0))
                        self.usage[key] = (self.usage[key] or 0) + value


class HorizonResearchEvalAgent(CodexResearchEvalAgent):
    """The shared harness with an opt-in active clock and snapshot observers."""

    def __init__(self, *, horizon, **kwargs):
        super().__init__(wall_sec=float("inf"), max_turns=horizon["max_turns"], **kwargs)
        self.horizon = horizon

    @staticmethod
    def name():
        return "codex-research-eval-horizon"

    async def _loop(self, instruction, environment, t0, traj, turns, notes):
        self.budget = ActiveBudget(self.horizon["active_seconds"])
        snapshots = Snapshots(self.directory, environment.environment)
        actions = 0
        first_intent = False
        gate_opened = False

        async def capture(*labels):
            async with self.budget.pause("snapshot"):
                await snapshots.capture(*labels, action_count=actions)

        async def progress(event, *, gate=False):
            nonlocal actions, first_intent, gate_opened
            if event == "action":
                actions += 1
                if actions % self.horizon["snapshot_every_actions"] == 0:
                    await capture("interval")
            elif not first_intent:
                await capture("first_completion_intent", *(["before_verification"] if gate else []))
                first_intent = True
                gate_opened = gate

        self._progress_hook = progress
        try:
            async with self.budget.enforce():
                await super()._loop(instruction, environment, t0, traj, turns, notes)
                await capture("final", *(["after_verification"] if gate_opened else []))
        except TimeoutError:
            if not self.budget.deadline.expired():
                raise
            if environment.interrupted_command:
                self.failure = "active_deadline_during_command"
                raise HarnessError("Active deadline interrupted a running command") from None
            self._stop_reason = "active_deadline"
            started = time.monotonic()
            try:
                await snapshots.capture("final", "active_deadline",
                                        *(["after_verification"] if gate_opened else []),
                                        action_count=actions)
            finally:
                self.budget.excluded["snapshot"] += time.monotonic() - started
        except QuotaStop:
            # The quota read happens between model turns. The shell is idle.
            started = time.monotonic()
            try:
                await snapshots.capture("final", "quota_stop", action_count=actions)
            except Exception as error:
                append(self.directory / "snapshot-failures.jsonl", {
                    "reason": "quota_stop", "error_type": type(error).__name__,
                })
            finally:
                self.budget.excluded["snapshot"] += time.monotonic() - started
            raise
        finally:
            del self._progress_hook
