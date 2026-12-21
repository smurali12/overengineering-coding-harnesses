import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from study.paired import analyze
from study.quota import quota_state
from study.runner import matrix, verify_replication_checkout

try:
    from study.research_eval import CodexResearchEvalAgent, PRESETS, QuotaStop, require_quota, text_response
except ModuleNotFoundError as error:
    if error.name != "harbor":
        raise
    raise unittest.SkipTest("Harbor installation required") from error
from study.historical_agent import AblationAgent, BASE_SYSTEM, TIPS, VERIFY_PROMPT
from study.protocol import AppServer, ProtocolError

ROOT = Path(__file__).resolve().parents[1]
PILOT = json.loads((ROOT / "configs/research-eval.pilot.json").read_text())


class Protocol:
    def __init__(self, *, extra=None, environments=None, model="gpt-6-sol", mcp=False):
        self.calls = []
        self.extra = extra
        self.environments = [] if environments is None else environments
        self.model = model
        self.mcp = mcp
        self.events = []

    async def call(self, method, params):
        self.calls.append((method, params))
        if method == "thread/start":
            return {"thread": {"id": "t", "environments": self.environments},
                    "model": self.model, "reasoningEffort": "high", "modelProvider": "openai"}
        if method == "mcpServerStatus/list":
            return {"data": [{"name": "unexpected"}] if self.mcp else []}
        if method == "turn/start":
            self.events = [self.extra] if self.extra else []
            self.events += [
                {"method": "thread/tokenUsage/updated", "params": {
                    "threadId": "t", "tokenUsage": {"total": {"inputTokens": 9, "outputTokens": 4}}}},
                {"method": "item/completed", "params": {
                    "threadId": "t", "item": {"type": "agentMessage", "phase": "final_answer",
                                              "text": "DONE"}}},
                {"method": "turn/completed", "params": {"threadId": "t", "turn": {
                    "id": "u", "status": "completed"}}},
            ]
            return {"turn": {"id": "u"}}
        raise AssertionError(method)


class ReplicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_response_has_no_environment_or_tools(self):
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path(temp)
            server = Protocol()
            observed = {}
            self.assertEqual(await text_response(server, "gpt-6-sol", "high", cwd,
                                                 "system", "prompt", cwd / "events", observed), "DONE")
            thread = server.calls[0][1]
            turn = server.calls[-1][1]
            self.assertEqual(thread["environments"], [])
            self.assertEqual(turn["environments"], [])
            self.assertEqual(thread["dynamicTools"], [])
            self.assertFalse(thread["allowProviderModelFallback"])
            self.assertEqual(observed["usage"]["total"]["inputTokens"], 9)

    async def test_invalid_bindings_and_native_tool_items_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path(temp)
            for server in (Protocol(environments=[{"environmentId": "local"}]),
                           Protocol(model="wrong"), Protocol(mcp=True)):
                with self.assertRaises(ProtocolError):
                    await text_response(server, "gpt-6-sol", "high", cwd, "", "", cwd / "log", {})
                self.assertNotIn("turn/start", [method for method, _ in server.calls])
            for event in (
                {"method": "item/started", "params": {"item": {"type": "commandExecution"}}},
                {"id": 4, "method": "item/tool/call", "params": {}},
                {"method": "model/rerouted"},
            ):
                with self.assertRaises(ProtocolError):
                    await text_response(Protocol(extra=event), "gpt-6-sol", "high",
                                        cwd, "", "", cwd / "log", {})

    async def test_native_sleep_fails_closed(self):
        # Synthetic protocol sequence. Never include account or provider journals.
        ids = {"threadId": "t", "turnId": "u"}
        events = {
            "call-001": [
                {"method": "item/completed", "params": {**ids, "item": {
                    "type": "agentMessage", "text": "inspect the repository"}}},
                {"method": "turn/completed", "params": {**ids, "turn": {
                    "id": "u", "status": "completed"}}},
            ],
            "call-002": [
                {"method": "thread/tokenUsage/updated", "params": {**ids, "tokenUsage": {
                    "total": {"totalTokens": 123}}}},
                {"method": "item/started", "params": {**ids, "item": {
                    "type": "sleep", "id": "s", "durationMs": 1000}}},
            ],
        }

        class Replay(Protocol):
            def __init__(self, recorded):
                super().__init__()
                self.recorded = recorded
                first = recorded[0]["params"]
                self.thread_id, self.turn_id = first["threadId"], first["turnId"]

            async def call(self, method, params):
                response = await super().call(method, params)
                if method == "thread/start":
                    response["thread"]["id"] = self.thread_id
                elif method == "turn/start":
                    self.events = self.recorded.copy()
                    response["turn"]["id"] = self.turn_id
                return response

        with tempfile.TemporaryDirectory() as temp:
            cwd = Path(temp)
            plan = await text_response(
                Replay(events["call-001"]), "gpt-6-sol", "high", cwd, "", "", cwd / "plan", {},
            )
            self.assertIn("inspect the repository", plan)
            observed = {}
            with self.assertRaisesRegex(ProtocolError, "text-only mode: sleep"):
                await text_response(
                    Replay(events["call-002"]), "gpt-6-sol", "high", cwd, "", "", cwd / "action", observed,
                )
            self.assertEqual(observed["blocked_native_item"]["duration_ms"], 1000)
            self.assertIsNone(observed["blocked_native_item"]["completed_at_ms"])
            self.assertEqual(observed["usage"]["total"]["totalTokens"], 123)
            last = json.loads((cwd / "action").read_text().splitlines()[-1])
            self.assertEqual(last["event"], events["call-002"][-1])

    async def test_text_only_feature_must_be_reported_disabled(self):
        server = AppServer(".", text_only=True)
        for features in ([], [{"name": "sleep_tool", "enabled": True}]):
            server.call = AsyncMock(return_value={"data": features})
            with self.assertRaisesRegex(ProtocolError, "sleep_tool"):
                await server.require_sleep_disabled()
        server.call = AsyncMock(side_effect=[
            {"data": [], "nextCursor": "next"},
            {"data": [{"name": "sleep_tool", "enabled": False}]},
        ])
        await server.require_sleep_disabled()

    async def test_protocol_failure_overrides_legacy_stop_reason(self):
        with tempfile.TemporaryDirectory() as temp:
            logs = Path(temp)
            agent = CodexResearchEvalAgent(
                logs_dir=logs, preset="full", effort="high", controller_home=logs,
                attempt_dir=logs, model_name="gpt-6-sol",
            )
            agent._call = AsyncMock(side_effect=["plan", ProtocolError("native sleep")])
            executor = AsyncMock()
            with patch.dict("os.environ", {"STUDY_REVIEWED": "1"}):
                with self.assertRaises(ProtocolError):
                    await agent.run("task", SimpleNamespace(exec=executor), SimpleNamespace())
            executor.assert_not_called()
            outcome = json.loads((logs / "agent-result.json").read_text())
            summary = json.loads((logs / "trajectory.json").read_text())["summary"]
            self.assertEqual(outcome["status"], "protocol_error")
            self.assertEqual(outcome["stop_reason"], "protocol_error")
            self.assertEqual(summary["stop_reason"], "protocol_error")

    async def test_quota_blocks_an_external_call(self):
        with tempfile.TemporaryDirectory() as temp:
            server = SimpleNamespace(call=AsyncMock(return_value={"ordinaryUsageAllowed": False}))
            with self.assertRaises(QuotaStop):
                await require_quota(server, Path(temp) / "log")
            server.call.assert_awaited_once_with("account/rateLimits/read")
            self.assertEqual(quota_state({"ordinaryUsageAllowed": False})[0], "paused")

    async def test_all_presets_keep_original_loop_and_prompt_parity(self):
        for preset, flags in PRESETS.items():
            with self.subTest(preset=preset), tempfile.TemporaryDirectory() as temp:
                logs = Path(temp)
                base = AblationAgent(logs_dir=logs, **flags)
                codex = CodexResearchEvalAgent(
                    logs_dir=logs, preset=preset, effort="high", controller_home=logs,
                    attempt_dir=logs, model_name="gpt-6-sol",
                )
                self.assertIs(type(codex)._loop, AblationAgent._loop)
                for agent in (base, codex):
                    replies = ["visible plan"] if agent.use_plan else []
                    replies += ["\x60\x60\x60bash\nprintf first\n\x60\x60\x60\n\x60\x60\x60sh\nprintf second\n\x60\x60\x60", "DONE"]
                    if agent.use_verify:
                        replies += ["DONE"]
                    agent._call = AsyncMock(side_effect=replies)
                runs = []
                for agent in (base, codex):
                    env = SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(
                        stdout="x" * 5000, stderr=None, return_code=0,
                    )))
                    traj = []
                    await agent._loop("test task", env, time.time(), traj, [], [])
                    env.exec.assert_awaited_once_with("bash -lc 'printf second\n'", timeout_sec=180)
                    runs.append((agent._call.await_args_list, traj))
                self.assertEqual(*runs)
                calls, trajectory = runs[-1]
                self.assertEqual(calls[0].args[0], BASE_SYSTEM + (TIPS if preset not in {"bare", "no_tips"} else ""))
                self.assertEqual(any(VERIFY_PROMPT in c.args[1] for c in calls), preset not in {"bare", "no_verify"})
                self.assertEqual(any("omitted" in t.get("obs", "") for t in trajectory), preset != "no_truncate")

    def test_pilot_and_matched_analysis(self):
        cells = matrix(PILOT)
        self.assertEqual(len(cells), 8)
        checkout = ROOT / ".local/terminal-bench"
        if checkout.exists():
            verify_replication_checkout(checkout, PILOT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "manifest.json").write_text(json.dumps({"config": PILOT}))
            for i, (task, model, preset, *_rest) in enumerate(cells):
                if task != "embedding-drift-monitor" or model != "gpt-6-sol":
                    continue
                cell = root / f"{i:04d}"
                cell.mkdir()
                (cell / "complete.json").write_text(json.dumps({
                    "status": "scored", "rewards": {"reward": 1 if preset == "full" else 0},
                    "usage": {"calls": 1, "input_total": 20 if preset == "full" else 5, "output": 5},
                }))
            report = analyze(root)
            self.assertEqual(len(report["missing_cells"]), 6)
            result, = report["comparisons"]
            self.assertEqual(result["full_minus_bare_success"], 1)
            self.assertAlmostEqual(result["tokens"]["savings"], .6)
