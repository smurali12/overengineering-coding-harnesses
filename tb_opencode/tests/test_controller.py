"""Mock Docker integration for live controller mounting and cleanup, no inference."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from controller import run_live_controller


class LiveControllerTests(unittest.TestCase):

    def test_profile_stays_controller_side_and_cleanup_runs(self):
        calls = []
        count = 0
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'data/opencode').mkdir(parents=True)
            (root / 'data/opencode/opencode.db').touch()
            (root / 'config').mkdir()
            logs = root / 'logs'
            logs.mkdir()

            def run(argv, **kw):
                nonlocal count
                calls.append((argv, kw))
                tail = argv[3:]
                output = ''
                if tail[0] == 'create':
                    count += 1
                    output = ('b' if count == 1 else 'c') * 64 + '\n'
                elif tail[0] == 'inspect':
                    output = json.dumps([{
                        'HostConfig': {'Privileged': False, 'PidMode': '', 'NetworkMode': 'bridge'},
                        'Mounts': [{'Destination': p} for p in [
                            '/run/opencode-broker',
                            '/native-profile/data',
                            '/native-profile/config',
                        ]],
                    }])
                return subprocess.CompletedProcess(argv, 0, stdout=output, stderr='')
            with patch.dict(
                'os.environ',
                {
                    'OPENCODE_ACTIVE_SECONDS': '1500',
                    'OPENCODE_AUTH_ONLY': '1',
                    'OPENCODE_DIAGNOSTIC': '',
                    'OPENCODE_LIVE_PROFILE': str(root),
                    'OPENCODE_LIVE_MODEL': 'gpt-6-sol',
                    'OPENCODE_LIVE_APPROVED': 'no',
                },
            ), patch('controller.subprocess.run', side_effect=run):
                self.assertEqual(
                    run_live_controller(
                        'image',
                        'a' * 64,
                        'unix:///synthetic/docker.sock',
                        logs,
                        {'PATH': '/bin'},
                    ),
                    0,
                )
            creates = [argv for argv, _ in calls if argv[3] == 'create']
            self.assertEqual(len(creates), 2)
            self.assertIn('/native-profile/data', ' '.join(creates[1]))
            self.assertNotIn('/native-profile', ' '.join(creates[0]))
            self.assertNotIn('docker.sock', ' '.join(creates[1][4:]))
            self.assertIn('--network none', ' '.join(creates[0]))
            self.assertIn('--network bridge', ' '.join(creates[1]))
            self.assertTrue(json.loads((logs / 'controller-cleanup.json').read_text())['all_removed'])
            self.assertEqual(len([argv for argv, _ in calls if argv[3:5] == ['rm', '-f']]), 2)
            self.assertFalse(any(('OPENAI_API_KEY' in str(argv) for argv, _ in calls)))


class AuthenticationDiagnosisTests(unittest.TestCase):

    def test_reporting_preserves_specific_auth_cause(self):
        from controller import controller_failure
        with tempfile.TemporaryDirectory() as directory:
            logs = Path(directory)
            (logs / 'infrastructure.jsonl').write_text(json.dumps({
                'reason': 'subscription_auth_unavailable',
                'phase': 'native_auth_policy_activation',
            }) + '\n' + json.dumps({'reason': 'policy_activation_failed'}) + '\n')
            (logs / 'controller-result.jsonl').write_text(json.dumps({'termination': 'policy_activation_failed'}) + '\n')
            (logs / 'controller-cleanup.json').write_text(json.dumps({'all_removed': True}))
            record = controller_failure(logs)
            self.assertEqual(record['category'], 'subscription_auth_unavailable')
            self.assertEqual(record['phase'], 'native_auth_policy_activation')
            self.assertFalse(record['inference_dispatch_observed'])
            self.assertTrue(record['cleanup_complete'])
