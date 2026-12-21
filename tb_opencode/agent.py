"""Production native OpenCode agent using v3 driver/broker and official Harbor grading."""

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path

from harbor.agents.base import BaseAgent
from harbor.constants import MAIN_SERVICE_NAME
from harbor.environments.docker.docker import DockerEnvironment
from harbor.models.trial.paths import EnvironmentPaths

from controller import run_live_controller

ROOT = Path(__file__).resolve().parent


def resolve_docker_endpoint(parent, check_output=subprocess.check_output):
    """Resolve Docker CLI precedence before removing the caller's profile."""
    context = parent.get('DOCKER_CONTEXT')
    endpoint = parent.get('DOCKER_HOST')
    if context or not endpoint:
        if not context:
            context = check_output(
                ['docker', 'context', 'show'],
                env=parent,
                text=True,
                timeout=10,
            ).strip()
        endpoint = check_output(
            ['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}', '--', context],
            env=parent,
            text=True,
            timeout=10,
        ).strip()
    if not endpoint.startswith('unix:///') or any((ord(c) < 32 for c in endpoint)):
        raise RuntimeError('The local fixture requires a Unix Docker endpoint')
    return endpoint


async def prepare_agent_logs(environment, agent_log_dir):
    # Harbor copies these directories on backends without host mounts.
    result = await environment.ensure_dirs([agent_log_dir, EnvironmentPaths.artifacts_dir], chmod=False)
    if result is None:
        raise RuntimeError('Harbor did not initialize the container log directories')
    if result.return_code != 0:
        detail = (result.stderr or result.stdout or '').strip()
        raise RuntimeError(f'Harbor container log setup failed (exit {result.return_code}): {detail}')


class OpenCodeProduction(BaseAgent):

    @staticmethod
    def name():
        return 'opencode-native-production'

    def version(self):
        return '1.0'

    async def setup(self, environment):
        if not isinstance(environment, DockerEnvironment):
            raise RuntimeError('Docker required')
        await prepare_agent_logs(environment, self.environment_logs_dir)

    async def run(self, instruction, environment, context):
        phase = 'production_adapter_preflight'
        try:
            if os.environ.get('OPENCODE_ACTIVE_SECONDS') != '1500':
                raise RuntimeError('Frozen production budget required')
            if len(instruction.encode()) > 100000:
                raise RuntimeError('Instruction exceeds environment transport bound; never truncated')
            endpoint = resolve_docker_endpoint(os.environ.copy())
            phase = 'task_container_resolution'
            result = await environment._run_docker_compose_command(
                ['ps', '-q', MAIN_SERVICE_NAME],
                timeout_sec=10,
            )
            task = (result.stdout or '').strip()
            if not re.fullmatch('[0-9a-f]{64}', task):
                raise RuntimeError('Expected one designated running Harbor task container')
            phase = 'task_identity_validation'
            records = json.loads(subprocess.check_output(
                ['docker', '--host', endpoint, 'inspect', task],
                text=True,
                env={k: v for k, v in os.environ.items() if k != 'DOCKER_CONTEXT'},
                timeout=10,
            ))
            if len(records) != 1 or records[0]['Id'] != task or (not records[0]['State']['Running']):
                raise RuntimeError('Designated task container identity/state mismatch')
            (self.logs_dir / 'container-resolution.json').write_text(json.dumps({
                'container_id': task,
                'service': MAIN_SERVICE_NAME,
                'running': True,
                'resolution': 'Harbor project-scoped compose ps',
            }) + '\n')
            inspected = records[0]
            config = inspected['HostConfig']
            if config['Privileged'] or config['PidMode'] or config['NetworkMode'] != 'none':
                raise RuntimeError('Task isolation mismatch')
            for mount in inspected['Mounts']:
                if mount['Destination'] not in {'/logs/agent', '/logs/artifacts', '/logs/verifier'}:
                    raise RuntimeError('Unexpected task mount')
            if os.environ.get('OPENCODE_DIAGNOSTIC') == 'sustained':
                phase = 'legacy_reproduction'
                # Disposable diagnostic only. Never start a blocked process or kill this task.
                await environment.upload_file(
                    ROOT / 'tests/legacy-supervisor.py',
                    '/tmp/legacy-supervisor.py',
                )
                reproduction = await environment.exec("""set -eu
test ! -e /app/oc-acceptance.txt
if command -v rg >/dev/null; then echo unexpected_search_dependency; exit 1; fi
token=88888888888888888888888888888888
old=0
python3 /tmp/legacy-supervisor.py run "$token" rg --files . >/dev/null 2>/tmp/legacy.err || old=$?
test "$old" -ne 0
grep -q FileNotFoundError /tmp/legacy.err
verify=0
python3 /tmp/legacy-supervisor.py verify "$token" || verify=$?
test "$verify" -eq 125
rmdir "/tmp/opencode-driver-processes/$token"
rm /tmp/legacy-supervisor.py /tmp/legacy.err
echo ENOENT_VERIFY_125""", timeout_sec=10)
                if reproduction.return_code or reproduction.stdout.strip() != 'ENOENT_VERIFY_125':
                    raise RuntimeError('Unconfirmed v2 reproduction')
                (self.logs_dir / 'legacy-reproduction.json').write_text(json.dumps({
                    'missing_rg': True,
                    'verify': 125,
                }))
            phase = 'task_driver_setup'
            for name in ('container-files.py', 'container-process.py'):
                await environment.upload_file(ROOT / 'backend' / name, f'/tmp/{name}')
            response = await environment.exec(
                'install -d /opt/opencode-fixture /tmp/opencode && install -m 0555 /tmp/container-files.py /opt/opencode-fixture/container-files.py && install -m 0555 /tmp/container-process.py /opt/opencode-fixture/container-process.py',
                timeout_sec=10,
            )
            if response.return_code:
                raise RuntimeError('Driver support installation failed')
            (self.logs_dir / 'task-isolation.json').write_text(json.dumps({
                'network': 'none',
                'privileged': False,
                'profile_mounted': False,
            }) + '\n')
            env = {key: os.environ[key] for key in (
                'PATH',
                'HOME',
                'USER',
                'TMPDIR',
            ) if key in os.environ}
            env['DOCKER_HOST'] = endpoint
            old = os.environ.get('OPENCODE_TASK_INSTRUCTION')
            os.environ['OPENCODE_TASK_INSTRUCTION'] = instruction
            try:
                phase = 'native_controller_startup'
                await asyncio.to_thread(
                    run_live_controller,
                    os.environ['OPENCODE_PARITY_CONTROLLER_IMAGE'],
                    task,
                    endpoint,
                    self.logs_dir,
                    env,
                )
            finally:
                if old is None:
                    os.environ.pop('OPENCODE_TASK_INSTRUCTION', None)
                else:
                    os.environ['OPENCODE_TASK_INSTRUCTION'] = old
        except Exception as error:
            terminal = self.logs_dir / 'controller-result.jsonl'
            last = json.loads(terminal.read_text().splitlines()[-1]) if (
                terminal.is_file()
                and terminal.stat().st_size
            ) else {}
            record = {
                'phase': last.get('phase', phase),
                'reason': last.get('termination') if last.get('status') == 'infrastructure_interruption' else type(error).__name__,
                'source': 'harbor_adapter',
            }
            with (self.logs_dir / 'infrastructure.jsonl').open('a') as output:
                output.write(json.dumps(record) + '\n')
            raise
