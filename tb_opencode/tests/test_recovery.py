import contextlib
import ctypes
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run as runner
from diagnostics import validate

SUPPORT = Path(__file__).resolve().parents[1]


class Recovery(unittest.TestCase):

    def test_legacy_missing_search_and_recovery(self):
        legacy = runpy.run_path(str(SUPPORT / 'tests/legacy-supervisor.py'))
        new = runpy.run_path(str(SUPPORT / 'backend/container-process.py'))
        token = 'a' * 32
        with tempfile.TemporaryDirectory() as root, patch.dict(
            os.environ,
            PATH=root,
        ), patch.object(ctypes, 'CDLL') as libc:
            # Linux subreaper setup alone is substituted on macOS. Popen and
            # both versions of the supervisor's marker verification are real.
            libc.return_value.prctl.return_value = 0
            base = Path(root)
            for source in [legacy, new]:
                source['request_dir'].__globals__['BASE'] = base
            folder = legacy['request_dir'](token)
            with self.assertRaises(FileNotFoundError):
                legacy['run'](folder, ['rg', '--files'])
            with patch.object(sys, 'argv', ['helper', 'verify', token]):
                self.assertEqual(legacy['main'](), 125)
                for argv, code in (
                    (['rg', '--files'], 127),
                    ([sys.executable, '-c', 'raise SystemExit(7)'], 7),
                    ([sys.executable, '-c', 'pass'], 0),
                ):
                    with contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(new['run'](new['request_dir'](token), [root, *argv]), code)
                    self.assertEqual(new['main'](), 0)

    def test_invalid_or_duplicate_score_never_schedules(self):
        c = {'cell': '0000', 'model': 'gpt-6-sol', 'task_digest': 'x'}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            for i in [1, 2]:
                (out / f'0000/attempt-000{i}').mkdir(parents=True)
            for attempt in (out / '0000').iterdir():
                (attempt / 'manifest.json').write_text(json.dumps({
                    **c, 'launcher': runner.LAUNCHER, 'execution_backend': 'execution-backend-v3',
                    'freeze_sha256': runner.sha(SUPPORT / 'release.json'),
                }))
            with patch.object(runner, 'normalize', return_value=dict(**c, official=True)):
                with self.assertRaisesRegex(RuntimeError, 'Duplicate'):
                    runner.scored_attempt(c, out)
            with patch.object(
                runner,
                'normalize',
                return_value=dict(c, official=True, model='different'),
            ):
                with self.assertRaisesRegex(RuntimeError, 'Conflicting'):
                    runner.scored_attempt(c, out)
            result = out / '0000/attempt-0001/harbor/job/trial/result.json'
            result.parent.mkdir(parents=True)
            result.write_text('bad')
            with self.assertRaisesRegex(RuntimeError, 'Unreconciled'):
                runner.scored_attempt(c, out)

    def test_invalid_diagnostic_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'acceptance.json'
            path.write_text('{"status":"FAIL"}')
            with self.assertRaises(RuntimeError):
                validate(path, {})
