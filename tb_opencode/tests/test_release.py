"""Exercise production packaging and fail-closed mode selection without starting Docker."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import OpenCodeProduction
from image_builder import PIN, controller_image
from protocol import ROOT, harbor_command, harbor_environment, verify_release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.protocol = json.loads((ROOT / 'protocol.json').read_text())
        self.cell = self.protocol['cells'][0]

    def test_manifest(self):
        verify_release()
        self.assertEqual(PIN, self.protocol['opencode_commit'])
        self.assertEqual(
            [(cell['task'], cell['model'], cell['effort']) for cell in self.protocol['cells']],
            [(task, model, 'high') for task in ('embedding-drift-monitor', 'session-window-debug')
             for model in ('gpt-6-sol', 'gpt-6.2-sol')],
        )
        command = harbor_command(self.cell, ROOT)
        self.assertEqual(command[command.index('--agent') + 1], f'agent:{OpenCodeProduction.__name__}')
        self.assertEqual(command[command.index('--max-retries') + 1], '0')

    def test_inherited_flags_cannot_enable_live_mode(self):
        with patch.dict(os.environ, {'OPENCODE_LIVE_APPROVED': 'yes', 'OPENCODE_LIVE_PROFILE': 'old'}):
            env = harbor_environment(self.cell, 'test', mode='sustained')
            self.assertNotIn('OPENCODE_LIVE_PROFILE', env)
            self.assertEqual(env['OPENCODE_LIVE_APPROVED'], 'no')
            env = harbor_environment(self.cell, 'test', mode='auth', profile=Path('synthetic'))
            self.assertEqual(env['OPENCODE_AUTH_ONLY'], '1')
            self.assertEqual(env['OPENCODE_LIVE_APPROVED'], 'no')
            with self.assertRaises(ValueError):
                harbor_environment(self.cell, 'test', mode='quota', profile=Path('synthetic'))
            with self.assertRaises(ValueError):
                harbor_environment(self.cell, 'test', mode='live')

    def test_staging_excludes_profiles_and_runs(self):
        staged = []
        def inspect(argv, **kwargs):
            if argv[0] == 'git':
                self.assertEqual(argv[-2:], ['archive', PIN])
                kwargs['stdout'].write(b'stub archive')
            elif argv[:2] == ['docker', 'build']:
                stage = Path(argv[-1])
                files = {p.name for p in stage.iterdir()}
                self.assertEqual(files, {
                    'Dockerfile', 'source.tar', 'rg', 'execution-broker.mjs', 'broker-client.mjs',
                    'harbor-driver.mjs', 'unattended.ts', 'native-live-session.ts', 'native-live-entry.sh',
                    'native-live-plugin.ts', 'native-live-policy.mjs', 'production-diagnostic.ts',
                })
                for line in (stage / 'Dockerfile').read_text().splitlines():
                    if line.startswith('COPY ') and not line.startswith('COPY --from='):
                        self.assertTrue(set(line.split()[1:-1]) <= files)
                staged.append(True)
            else:
                self.assertEqual(argv[:3], ['docker', 'image', 'rm'])
            return subprocess.CompletedProcess(argv, 0)

        with tempfile.TemporaryDirectory() as folder, patch('image_builder.subprocess.run', side_effect=inspect):
            with controller_image(Path(folder)):
                self.assertEqual(staged, [True])
