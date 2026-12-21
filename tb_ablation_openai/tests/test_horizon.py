import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from study.horizon import ActiveBudget
from study.runner import matrix

try:
    from study.research_eval import HorizonResearchEvalAgent, QuotaStop, RecordedEnvironment
    from study.snapshots import Snapshots, digest
    from study.horizon_preflight import verify_preflight
    from study.historical_agent import HarnessError
except ModuleNotFoundError as error:
    if error.name != "harbor":
        raise
    raise unittest.SkipTest("Harbor installation required") from error


class HorizonTests(unittest.IsolatedAsyncioTestCase):
    async def test_clock_pauses_and_then_expires(self):
        budget = ActiveBudget(0.03)
        with self.assertRaises(TimeoutError):
            async with budget.enforce():
                async with budget.pause("quota"):
                    await asyncio.sleep(0.04)
                self.assertGreater(budget.deadline.when(), asyncio.get_running_loop().time())
                await asyncio.sleep(1)
        self.assertGreaterEqual(budget.excluded["quota"], 0.04)
        self.assertTrue(budget.deadline.expired())

    async def test_snapshot_archive_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = SimpleNamespace(
                exec=AsyncMock(return_value=SimpleNamespace(return_code=0)),
                download_file=AsyncMock(side_effect=lambda source, target: target.write_bytes(b"opaque")),
            )
            await Snapshots(root, env).capture("interval", action_count=10)
            folder = root / "snapshots"
            row = json.loads((folder / "index.jsonl").read_text())
            self.assertEqual(row["labels"], ["interval"])
            self.assertEqual(row["sha256"], digest(folder / row["file"]))
            self.assertIn("--one-file-system -C /app", env.exec.await_args_list[0].args[0])
            self.assertEqual(env.exec.await_args_list[0].kwargs["user"], "root")
            self.assertIn("rm -f", env.exec.await_args_list[-1].args[0])

    async def test_full_and_bare_events_and_quota_stop(self):
        for preset, responses, expected in (
            ("full", ["plan", "```bash\ntrue\n```", "DONE", "DONE"],
             [("interval",), ("first_completion_intent", "before_verification"),
              ("final", "after_verification")]),
            ("bare", ["DONE"], [("first_completion_intent",), ("final",)]),
            ("bare", [QuotaStop("paused")], [("final", "quota_stop")]),
        ):
            with self.subTest(preset=preset), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                env = SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(
                    stdout="", stderr="", return_code=0)))
                agent = HorizonResearchEvalAgent(
                    preset=preset, effort="high", controller_home=root, attempt_dir=root,
                    model_name="gpt-6-sol", logs_dir=root,
                    horizon={"active_seconds": 10, "max_turns": 300, "snapshot_every_actions": 1},
                )
                agent._call = AsyncMock(side_effect=responses)
                with patch.object(Snapshots, "capture", new_callable=AsyncMock) as capture:
                    run = agent._loop("task", RecordedEnvironment(env, root / "terminal.jsonl"),
                                      0, [], [], [])
                    if isinstance(responses[0], QuotaStop):
                        with self.assertRaises(QuotaStop):
                            await run
                    else:
                        await run
                        self.assertEqual(agent._stop_reason, "done")
                    self.assertEqual([call.args for call in capture.await_args_list], expected)

    async def test_deadline_during_command_quarantines_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            async def command(*args, **kwargs):
                await asyncio.sleep(1)

            environment = RecordedEnvironment(SimpleNamespace(exec=command), root / "terminal.jsonl")
            agent = HorizonResearchEvalAgent(
                preset="bare", effort="high", controller_home=root, attempt_dir=root,
                model_name="gpt-6-sol", logs_dir=root,
                horizon={"active_seconds": 0.03, "max_turns": 300, "snapshot_every_actions": 1},
            )
            agent._call = AsyncMock(return_value="```bash\ntrue\n```")
            with self.assertRaises(HarnessError):
                await agent._loop("task", environment, 0, [], [], [])
            self.assertTrue(environment.interrupted_command)
            self.assertEqual(agent.failure, "active_deadline_during_command")

    def test_live_start_requires_preflight_report(self):
        with self.assertRaisesRegex(ValueError, "passing --preflight-report"):
            verify_preflight({}, None)

    def test_frozen_matrix_and_historical_protocol(self):
        historic = json.loads(Path("configs/research-eval.pilot.json").read_text())
        exploratory = json.loads(Path("configs/research-eval.horizon-exploratory.json").read_text())
        self.assertNotIn("horizon", historic)
        cells = matrix(exploratory)
        self.assertEqual(len(set(cells)), 16)
        self.assertEqual(cells, matrix(exploratory))
        for offset in range(0, 16, 4):
            self.assertEqual(len({cell[0] for cell in cells[offset:offset + 4]}), 1)
