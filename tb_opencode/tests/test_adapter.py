"""Exercise installed Harbor 0.28.0's REAL compose method through production.run.
Only the OS process/inspect, upload and execution boundaries are mocked.
"""

import importlib.metadata
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, PropertyMock, patch

from harbor.constants import MAIN_SERVICE_NAME
from harbor.environments.base import ExecResult
from harbor.environments.docker.docker import DockerEnvironment

from agent import OpenCodeProduction


class InstalledHarborCompatibilityTests(unittest.IsolatedAsyncioTestCase):

    async def exercise(self, output, container_output, snapshot=None):
        self.assertEqual(importlib.metadata.version('harbor'), '0.28.0')
        self.assertFalse(hasattr(DockerEnvironment, '_find_container_id'))
        signature = inspect.signature(DockerEnvironment._run_docker_compose_command)
        signature.bind(None, ['ps', '-q', MAIN_SERVICE_NAME], timeout_sec=10)
        # Real class and real compose implementation, no mock of the lookup API.
        environment = object.__new__(DockerEnvironment)
        environment.session_id = 'production-compatibility-test'
        environment.environment_dir = output
        process = object()
        result = ExecResult(stdout=container_output, stderr='', return_code=0)
        snapshot = (
            snapshot
            or [{
                'Id': 'a' * 64,
                'State': {'Running': True},
                'HostConfig': {'Privileged': False, 'PidMode': '', 'NetworkMode': 'none'},
                'Mounts': [],
            }]
        )
        agent = OpenCodeProduction(logs_dir=output)
        reached = []

        def boundary(image, task, endpoint, logs, env):
            self.assertEqual(os.environ['OPENCODE_AUTH_ONLY'], '1')
            self.assertEqual(task, 'a' * 64)
            reached.append(task)
        with (
            patch.object(DockerEnvironment, '_docker_compose_paths', new_callable=PropertyMock, return_value=[]),
            patch.object(environment, '_compose_env_vars', return_value={'PATH': os.environ['PATH']}),
            patch.object(environment, '_collect_buffered_output', new=AsyncMock(return_value=result)),
            patch('asyncio.create_subprocess_exec', new=AsyncMock(return_value=process)) as spawn,
            patch.object(environment, 'upload_file', autospec=True),
            patch.object(environment, 'exec', autospec=True, return_value=ExecResult(stdout='', stderr='', return_code=0)),
            patch('agent.resolve_docker_endpoint', return_value='unix:///synthetic/docker.sock'),
            patch('agent.subprocess.check_output', return_value=json.dumps(snapshot)),
            patch('agent.run_live_controller', side_effect=boundary),
            patch.dict(os.environ, {
                'OPENCODE_ACTIVE_SECONDS': '1500', 'OPENCODE_AUTH_ONLY': '1',
                'OPENCODE_PARITY_CONTROLLER_IMAGE': 'image', 'OPENCODE_DIAGNOSTIC': '',
            }),
        ):
            await agent.run('unchanged official instruction', environment, None)
            command = spawn.call_args.args
            self.assertIn('--project-name', command)
            self.assertIn('production-compatibility-test', command)
            self.assertEqual(list(command[-3:]), ['ps', '-q', MAIN_SERVICE_NAME])
        return reached

    async def test_actual_harbor_compose_path_reaches_preinference_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.assertEqual(await self.exercise(output, 'a' * 64 + '\n'), ['a' * 64])
            self.assertEqual(
                json.loads((output / 'container-resolution.json').read_text())['container_id'],
                'a' * 64,
            )

    async def test_ambiguous_ids_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, 'Expected one designated'):
                await self.exercise(Path(directory), 'a' * 64 + '\n' + 'b' * 64 + '\n')
            failure = json.loads((Path(directory) / 'infrastructure.jsonl').read_text())
            self.assertEqual(failure['phase'], 'task_container_resolution')

    async def test_stopped_or_foreign_identity_is_rejected(self):
        for identifier, running in [('a' * 64, False), ('b' * 64, True)]:
            with tempfile.TemporaryDirectory() as directory:
                snapshot = [{'Id': identifier, 'State': {'Running': running}}]
                with self.assertRaisesRegex(RuntimeError, 'identity/state mismatch'):
                    await self.exercise(Path(directory), 'a' * 64, snapshot)
                failure = json.loads((Path(directory) / 'infrastructure.jsonl').read_text())
                self.assertEqual(failure['phase'], 'task_identity_validation')
