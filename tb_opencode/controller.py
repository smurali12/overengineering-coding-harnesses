"""Launch a subscription or diagnostic controller with a single-task execution broker."""

import json
import os
import secrets
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4


def controller_failure(logs):

    def rows(name):
        path = logs / name
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []
    result = rows('controller-result.jsonl')
    infra = rows('infrastructure.jsonl')
    # Preserve the FIRST specific error, not a later generic activation wrapper.
    specific = infra[0] if infra else {}
    last = result[-1] if result else {}
    cleanup = json.loads((logs / 'controller-cleanup.json').read_text()) if (logs / 'controller-cleanup.json').is_file() else {}
    dispatches = rows('inference.jsonl')
    return {
        'phase': specific.get('phase', last.get('phase', 'controller_startup')),
        'category': specific.get('reason', last.get('termination', 'controller_failed')),
        'controller_termination': last.get('termination'),
        'inference_dispatch_observed': any((row.get('event') in {
            'http.dispatch',
            'ws.dispatch',
        } for row in dispatches)),
        'cleanup_complete': cleanup.get('all_removed'),
        'artifacts': str(logs),
    }


def run_live_controller(image, task, endpoint, logs, env):
    diagnostic = os.environ.get('OPENCODE_DIAGNOSTIC', '')
    if diagnostic and ((
        diagnostic not in ('sustained', 'budget', 'transport', 'quota')
        or os.environ.get('OPENCODE_LIVE_APPROVED') != 'no'
        or os.environ.get('OPENCODE_AUTH_ONLY') != '0'
    )):
        raise RuntimeError('Invalid diagnostic mode')
    profile = None if diagnostic else Path(os.environ['OPENCODE_LIVE_PROFILE']).resolve()
    selected = os.environ['OPENCODE_LIVE_MODEL']
    auth_only = os.environ.get('OPENCODE_AUTH_ONLY') == '1'
    active_seconds = int(os.environ.get('OPENCODE_ACTIVE_SECONDS', '90'))
    if diagnostic:
        active_seconds = 12 if diagnostic == 'budget' else 90
    if active_seconds not in (90, 1500) and (not diagnostic):
        raise RuntimeError('Unreviewed controller budget')
    if selected not in {
        'gpt-6-sol',
        'gpt-6.2-sol',
    } or (not diagnostic and (not auth_only) and (os.environ.get('OPENCODE_LIVE_APPROVED') != 'yes')):
        raise RuntimeError('Explicit live approval required')
    if not diagnostic and (not (profile / 'data/opencode/opencode.db').is_file()):
        raise RuntimeError('Existing native profile database required; no enrollment or export')
    volume = f'opencode-live-broker-{uuid4().hex}'
    socket = os.environ.get('OPENCODE_PARITY_DOCKER_SOCKET', endpoint.removeprefix('unix://'))
    cli = ['docker', '--host', endpoint]
    broker_env = {
        **env,
        'OPENCODE_BROKER_KEY': secrets.token_hex(32),
        'OPENCODE_DIAGNOSTIC': diagnostic,
        'OPENCODE_DIAGNOSTIC_TASK': os.environ.get('OPENCODE_DIAGNOSTIC_TASK', ''),
        'OPENCODE_LIVE_APPROVED': 'no' if diagnostic or auth_only else 'yes',
        'OPENCODE_LIVE_MODEL': selected,
        'OPENCODE_AUTH_ONLY': '1' if auth_only else '0',
        'OPENCODE_ACTIVE_SECONDS': str(active_seconds),
        'OPENCODE_TASK_INSTRUCTION': os.environ.get('OPENCODE_TASK_INSTRUCTION', ''),
    }

    def docker(*args, **kw):
        return subprocess.run([*cli, *args], check=True, env=broker_env, **kw)
    share = f'type=volume,source={volume},target=/run/opencode-broker'
    control = '/run/opencode-broker/control.sock'
    with ExitStack() as cleanup:
        docker('volume', 'create', volume, capture_output=True)
        cleanup.callback(docker, 'volume', 'rm', volume, capture_output=True)
        broker = docker(
            'create',
            '--network',
            'none',
            '--mount',
            share,
            '--mount',
            f'type=bind,source={socket},target=/run/parity-controller.sock,readonly',
            '--env',
            'DOCKER_HOST=unix:///run/parity-controller.sock',
            '--env',
            'OPENCODE_BROKER_KEY',
            '--entrypoint',
            '/usr/local/bin/bun',
            image,
            '/opt/parity/execution-broker.mjs',
            task,
            control,
            capture_output=True,
            text=True,
        ).stdout.strip()
        cleanup.callback(docker, 'rm', '-f', broker, capture_output=True)
        docker('start', broker, capture_output=True)
        for _ in range(40):
            if subprocess.run(
                [*cli, 'exec', broker, 'test', '-S', control],
                env=broker_env,
                capture_output=True,
            ).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError('Broker startup failed')
        if active_seconds == 1500 or diagnostic:
            # Never mount the socket or a host directory in the task. Install
            # only the controller image's search dependency and private libs.
            with tempfile.TemporaryDirectory() as bundle:
                docker('cp', broker + ':/opt/search/.', bundle, timeout=15, capture_output=True)
                docker(
                    'cp',
                    bundle + '/.',
                    task + ':/opt/opencode-fixture/',
                    timeout=15,
                    capture_output=True,
                )
            probe = docker(
                'exec',
                task,
                '/bin/sh',
                '-ec',
                'cd /opt/opencode-fixture; chmod 0555 rg rg.bin; ln -s "$(command -v python3)" python3; ./python3 -V; ./rg --version; cd /app; test -w .; test ! -e /var/run/docker.sock; test ! -e /native-profile; test ! -e /tests; test ! -e /solution; sha256sum /opt/opencode-fixture/rg.bin /opt/opencode-fixture/container-process.py',
                timeout=10,
                capture_output=True,
                text=True,
            )
            (logs / 'task-dependencies.txt').write_text(probe.stdout)
        network = 'none' if diagnostic else 'bridge'
        mounts_args = [] if diagnostic else [
            '--mount',
            f"type=bind,source={profile / 'data'},target=/native-profile/data",
            '--mount',
            f"type=bind,source={profile / 'config'},target=/native-profile/config,readonly",
        ]
        controller = docker(
            'create',
            '--network',
            network,
            '--cpus',
            '1',
            '--memory',
            '1g',
            '--mount',
            f'{share},readonly',
            *mounts_args,
            '--env',
            'OPENCODE_DIAGNOSTIC',
            '--env',
            'OPENCODE_DIAGNOSTIC_TASK',
            '--env',
            'OPENCODE_BROKER_KEY',
            '--env',
            'OPENCODE_LIVE_MODEL',
            '--env',
            'OPENCODE_LIVE_APPROVED',
            '--env',
            'OPENCODE_AUTH_ONLY',
            '--env',
            'OPENCODE_ACTIVE_SECONDS',
            '--env',
            'OPENCODE_TASK_INSTRUCTION',
            image,
            task,
            capture_output=True,
            text=True,
        ).stdout.strip()
        cleanup.callback(docker, 'rm', '-f', controller, capture_output=True)
        record = json.loads(docker('inspect', controller, capture_output=True, text=True).stdout)[0]
        mounts = {m['Destination'] for m in record['Mounts']}
        if mounts != ({'/run/opencode-broker'} if diagnostic else {
            '/run/opencode-broker',
            '/native-profile/data',
            '/native-profile/config',
        }) or record['HostConfig']['Privileged'] or record['HostConfig']['PidMode'] or (record['HostConfig']['NetworkMode'] != network):
            raise RuntimeError('Unexpected live controller isolation')
        (logs / 'controller-isolation.json').write_text(json.dumps({
            'network': network,
            'docker_socket': False,
            'profile_scope': 'synthetic only' if diagnostic else 'trusted native process only',
            'task_network': 'none',
        }) + '\n')
        (logs / 'controller-identities.json').write_text(json.dumps({
            'controller': controller,
            'broker': broker,
            'task': task,
        }) + '\n')
        status = None
        host_started = time.monotonic()
        try:
            with (logs / 'controller-container.log').open('wb') as log:
                status = subprocess.run(
                    [*cli, 'start', '-a', controller],
                    env=broker_env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=active_seconds + 25,
                ).returncode
        except subprocess.TimeoutExpired:
            docker('kill', controller, capture_output=True, timeout=10)
            status = 124
            with (logs / 'infrastructure.jsonl').open('a') as output:
                print(
                    json.dumps(dict(reason='external_watchdog_timeout', phase='controller_watchdog')),
                    file=output,
                )
        finally:
            (logs / 'controller-walltime.json').write_text(json.dumps({
                'seconds': time.monotonic() - host_started,
                'active_budget_seconds': active_seconds,
                'external_watchdog_seconds': active_seconds + 25,
            }) + '\n')
            # Preserve incomplete attempts before teardown, including timeouts.
            docker('cp', f'{controller}:/out/.', str(logs), timeout=20)
            with (logs / 'broker.log').open('wb') as log:
                docker('logs', broker, stdout=log, stderr=subprocess.STDOUT)
    remaining = {}
    for identifier in (broker, controller):
        rows = docker(
            'ps',
            '-aq',
            '--no-trunc',
            '--filter',
            f'id={identifier}',
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        remaining[identifier] = identifier in rows
    (logs / 'controller-cleanup.json').write_text(json.dumps({
        'all_removed': not any(remaining.values()),
        'remaining': remaining,
    }) + '\n')
    if any(remaining.values()):
        raise RuntimeError('Controller or broker survived teardown')
    if status:
        detail = controller_failure(logs)
        raise RuntimeError(json.dumps(detail, sort_keys=True))
    return status
