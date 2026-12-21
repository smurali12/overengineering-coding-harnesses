"""Evidence for a blocked replay must not qualify as a completed check."""

import json
import tempfile
import unittest
from pathlib import Path

from gate import dispatch_evidence, fresh_boot


class PreflightRestart(unittest.TestCase):

    def test_absent_blocked_and_dispatched_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def record(name, **row):
                (root / (name + '.jsonl')).write_text(json.dumps(row) + '\n')
            record(
                'controller-result',
                status='authentication_preflight_completed',
                inference_dispatch_observed=False,
            )
            self.assertEqual(dispatch_evidence(root), 'unverified')
            record('authentication-preflight', status='PASS', inferenceDispatched=False)
            self.assertEqual(dispatch_evidence(root), 'verified_zero')
            record('auth-debug', event='model.request.hook')
            self.assertEqual(dispatch_evidence(root), 'request_attempt_observed')
            record('controller-result', termination='auth_preflight_inference_blocked',
                   inference_dispatch_observed=False)
            self.assertEqual(dispatch_evidence(root), 'attempt_blocked')
            record('inference', event='http.dispatch')
            self.assertEqual(dispatch_evidence(root), 'dispatch_observed')
            record('session-startup', event='prior_session_recovery_disabled')
            self.assertTrue(fresh_boot(root))
            with (root / 'session-startup.jsonl').open('a') as out:
                out.write('{}\n')
            self.assertFalse(fresh_boot(root))
