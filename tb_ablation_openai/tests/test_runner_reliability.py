import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from study.notify import notify
from study.protocol import RpcError
from study.quota import QuotaReadError, quota_state, read_quota_with_retry
from study.runner import wait_for_subscription
from study.watchdog import unexpected_exit


def internal(message="failed to fetch codex rate limits"):
    return RpcError("account/rateLimits/read", {"code": -32603, "message": message})


class QuotaRetries(unittest.IsolatedAsyncioTestCase):
    async def test_retries_same_read_only_rpc_and_records_wait(self):
        quota = {"ordinaryUsageAllowed": True}
        server = SimpleNamespace(call=AsyncMock(side_effect=[internal(), internal(), quota]))
        events, waited = [], []
        with patch("study.quota.asyncio.sleep", new_callable=AsyncMock) as sleep, patch(
            "study.quota.random.uniform", return_value=1,
        ):
            self.assertEqual(await read_quota_with_retry(server, events.append, waited.append), quota)
        self.assertEqual([call.args for call in server.call.await_args_list],
                         [("account/rateLimits/read",)] * 3)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [1, 2])
        self.assertEqual(len(waited), 4)
        self.assertEqual(events[-1]["status"], "received")

    async def test_persistent_internal_error_stops_at_four_reads(self):
        server = SimpleNamespace(call=AsyncMock(side_effect=internal()))
        events = []
        with patch("study.quota.asyncio.sleep", new_callable=AsyncMock) as sleep:
            with self.assertRaisesRegex(QuotaReadError, "quota_service_unavailable"):
                await read_quota_with_retry(server, events.append)
        self.assertEqual(server.call.await_count, 4)
        self.assertEqual(sleep.await_count, 3)
        self.assertEqual(events[-1]["rpc_code"], -32603)

    async def test_auth_and_protocol_errors_are_not_retried(self):
        for error, status in (
            (internal("HTTP 401"), "authentication_error"),
            (RpcError("account/rateLimits/read", {"code": -32602}), "protocol_error"),
        ):
            server = SimpleNamespace(call=AsyncMock(side_effect=error))
            with self.assertRaisesRegex(QuotaReadError, status):
                await read_quota_with_retry(server)
            server.call.assert_awaited_once()


class Notifications(unittest.TestCase):
    def test_delivery_failure_is_nonfatal(self):
        with patch.dict("os.environ", {"NTFY_TOPIC": "example", "NTFY_URL": "https://ntfy.sh"}), patch(
            "study.notify.build_opener", side_effect=OSError("sensitive"),
        ), patch("study.notify.sys.stderr") as stderr:
            self.assertFalse(notify("Test", "Test"))
            self.assertNotIn("sensitive", str(stderr.write.call_args_list))

    def test_watchdog_reports_child_exit_without_terminal_marker(self):
        with tempfile.TemporaryDirectory() as temp, patch("study.watchdog.notify") as publish:
            marker = Path(temp) / "marker.json"
            code = subprocess.run([sys.executable, "-c", "raise SystemExit(3)"], check=False).returncode
            marker.write_text(json.dumps({"event": "running", "model": "gpt-6-sol", "attempt": 3}))
            self.assertTrue(unexpected_exit(marker, code, "replication"))
            publish.assert_called_once()
            self.assertIn("attempt=3", publish.call_args.args[1])
            for state in ("paused", "completed"):
                marker.write_text(json.dumps({"event": state}))
                self.assertFalse(unexpected_exit(marker, 0, "replication"))
            publish.assert_called_once()


class PersistentQuotaWait(unittest.TestCase):
    def test_reset_sleep_then_recheck_weekly_and_five_hour_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exhausted = {"ordinaryUsageAllowed": False, "rateLimits": {
                "primary": {"usedPercent": 100, "resetsAt": 1100},
                "secondary": {"usedPercent": 100, "resetsAt": 1300}}}
            ready = {"ordinaryUsageAllowed": True, "rateLimits": {
                "primary": {"usedPercent": 1}, "secondary": {"usedPercent": 2}}}
            values = iter([(None, exhausted), (None, ready)])
            waits, events = [], []
            with patch("study.runner.preflight", side_effect=lambda *a, **k: next(values)), \
                    patch("study.runner.lifecycle", side_effect=lambda *a, **k: events.append((a, k))):
                catalog, quota, elapsed = wait_for_subscription(
                    root, root, text_only=True, log=root / "quota.jsonl",
                    state_path=root / "quota-wait.json", safety_seconds=60, poll_seconds=1800,
                    clock=lambda: 1000 + 360 * len(waits), sleeper=waits.append)
            self.assertIsNone(catalog)
            self.assertIs(quota, ready)
            self.assertEqual(waits, [360])
            self.assertGreater(elapsed, 0)
            self.assertFalse((root / "quota-wait.json").exists())
            self.assertTrue(any(event[0][1] == "waiting for subscription quota" for event in events))

    def test_unknown_quota_persists_wait_state_and_never_returns_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calls = []
            def read(*args, **kwargs):
                calls.append(1)
                if len(calls) == 2:
                    raise KeyboardInterrupt
                return [], {"ordinaryUsageAllowed": True}
            with patch("study.runner.preflight", side_effect=read), patch("study.runner.lifecycle"):
                with self.assertRaises(KeyboardInterrupt):
                    wait_for_subscription(root, root, text_only=True, log=root / "quota.jsonl",
                                          state_path=root / "quota-wait.json", sleeper=lambda _: None)
            self.assertEqual(json.loads((root / "quota-wait.json").read_text())["status"], "unknown")


class QuotaScheduling(unittest.TestCase):
    def setUp(self):
        # Artificial clock and windows model a temporarily exhausted subscription.
        bucket = {"primary": {"usedPercent": 100, "resetsAt": 2000},
                  "secondary": {"usedPercent": 50, "resetsAt": 3000}}
        self.responses = {"0014": {
            "time": 1500, "recorded_reset": 2000,
            "quota": {"ordinaryUsageAllowed": False, "rateLimits": bucket,
                      "rateLimitsByLimitId": {"codex": bucket}},
        }}

    def test_primary_window_reset(self):
        row = self.responses["0014"]
        self.assertEqual(quota_state(row["quota"], row["time"]), ("paused", 2000))

    def test_secondary_only_both_and_unattributed_denial(self):
        for primary, secondary, reset in ((58, 100, 3000),
                                           (100, 100, 3000),
                                           (58, 58, None)):
            with self.subTest(primary=primary, secondary=secondary):
                row = json.loads(json.dumps(self.responses["0014"]))
                quota = row["quota"]
                for bucket in (quota["rateLimits"], quota["rateLimitsByLimitId"]["codex"]):
                    bucket["primary"]["usedPercent"] = primary
                    bucket["secondary"]["usedPercent"] = secondary
                self.assertEqual(quota_state(quota, row["time"]), ("paused", reset))

    def test_restart_rechecks_immediately_then_polls_until_ready(self):
        record = self.responses["0014"]
        quota = record["quota"]
        now = record["time"]
        waits = []
        ready = {"ordinaryUsageAllowed": True, "rateLimits": {
            "primary": {"usedPercent": 0}, "secondary": {"usedPercent": 58}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "quota-wait.json"
            state_path.write_text(json.dumps({
                "status": "paused", "reset_at": record["recorded_reset"],
                "next_check_at": record["recorded_reset"] + 60, "waiting_started_at": now - 10,
            }))

            def sleep(seconds):
                state = json.loads(state_path.read_text())
                self.assertEqual(state["next_check_at"], now + sum(waits) + seconds)
                if not waits:
                    self.assertEqual(state["reset_at"], 2000)
                waits.append(seconds)

            failures = [QuotaReadError("quota_service_unavailable") for _ in range(4)]
            with patch("study.runner.preflight", side_effect=[([], quota), *failures, ([], ready)]), \
                    patch("study.runner.lifecycle") as lifecycle:
                _, result, elapsed = wait_for_subscription(
                    root, root, text_only=True, log=root / "quota.jsonl",
                    state_path=state_path, clock=lambda: now + sum(waits), sleeper=sleep,
                )
            self.assertEqual(waits, [300, 120, 240, 300, 300])
            self.assertEqual(result, ready)
            self.assertEqual(elapsed, sum(waits) + 10)
            self.assertFalse(state_path.exists())
            self.assertEqual(lifecycle.call_args.args[1], "quota available, resuming")

    def test_denial_without_exhausted_windows_has_bounded_poll(self):
        quota = {"ordinaryUsageAllowed": False, "rateLimits": {
            "primary": {"usedPercent": 50, "resetsAt": 2000},
            "secondary": {"usedPercent": 58, "resetsAt": 3000}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("study.runner.preflight", return_value=([], quota)), \
                    patch("study.runner.lifecycle"):
                def sleep(seconds):
                    self.assertEqual(seconds, 45)
                    state = json.loads((root / "quota-wait.json").read_text())
                    self.assertIsNone(state["reset_at"])
                    raise KeyboardInterrupt
                with self.assertRaises(KeyboardInterrupt):
                    wait_for_subscription(
                        root, root, text_only=True, log=root / "quota.jsonl",
                        state_path=root / "quota-wait.json", clock=lambda: 1000,
                        poll_seconds=45, sleeper=sleep,
                    )
