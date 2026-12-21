"""Shared release, task identity and Harbor arguments for all three entry points."""

import importlib.metadata
import json
import os
import subprocess
from pathlib import Path

from gate import sha

ROOT = Path(__file__).resolve().parent
PROFILE = Path.home() / '.local/share/researcheval-opencode-2.5.1'
LAUNCHER = 'opencode-pr-v1'


def verify(manifest):
    from harbor.publisher.packager import Packager
    verify_release()
    if subprocess.check_output(
        ['git', '-C', str(ROOT / '.local/terminal-bench'), 'rev-parse', 'HEAD'],
        text=True,
    ).strip() != manifest['benchmark_commit']:
        raise RuntimeError('Benchmark revision mismatch')
    for task in sorted({c['task'] for c in manifest['cells']}):
        digest, _ = Packager.compute_content_hash(ROOT / '.local/terminal-bench/tasks' / task)
        if any((c['task_digest'] != f'sha256:{digest}' for c in manifest['cells'] if c['task'] == task)):
            raise RuntimeError('Task digest mismatch: ' + task)
    if (
        manifest['active_seconds'] != 1500
        or manifest['concurrency'] != 1
        or manifest['resource_policy'] != 'ignore_cpu_memory'
    ):
        raise RuntimeError('Unreviewed budget/resource policy')
    if importlib.metadata.version('harbor') != '0.28.0':
        raise RuntimeError('Unexpected Harbor Python package')
    if subprocess.check_output(
        ['git', '-C', str(ROOT / '.local/opencode'), 'rev-parse', 'HEAD'],
        text=True,
    ).strip() != manifest['opencode_commit']:
        raise RuntimeError('OpenCode revision mismatch')


def verify_release():
    """Check the portable release, never an acceptance bundle from another checkout."""
    release = json.loads((ROOT / 'release.json').read_text())
    if release['launcher'] != LAUNCHER or not release['sha256']:
        raise RuntimeError('Incorrect or empty launcher release')
    for path, digest in release['sha256'].items():
        if sha(ROOT / path) != digest:
            raise RuntimeError(f'Production launcher freeze mismatch: {path}')


def harbor_command(cell, attempt):
    return [
        'harbor',
        'run',
        '--path',
        str(ROOT / '.local/terminal-bench/tasks' / cell['task']),
        '--agent',
        'agent:OpenCodeProduction',
        '--env',
        'docker',
        '--n-concurrent',
        '1',
        '--n-samples',
        '1',
        '--max-retries',
        '0',
        '--cpus',
        'ignore',
        '--memory',
        'ignore',
        '--extra-docker-compose',
        str(ROOT / 'network.yaml'),
        '--jobs-dir',
        str(attempt / 'harbor'),
    ]


def harbor_environment(cell, image, *, mode, profile=None):
    """Environment for the host Harbor CLI only. The agent builds a separate Docker allowlist."""
    scripted = mode in {"sustained", "budget", "quota", "transport"}
    if not scripted and mode not in {"auth", "live"}:
        raise ValueError("Unknown controller mode")
    if scripted != (profile is None):
        raise ValueError("Only auth and live controllers require a profile")

    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "OPENCODE_PARITY_CONTROLLER_IMAGE": image,
        "OPENCODE_LIVE_MODEL": cell["model"],
        "OPENCODE_DIAGNOSTIC": mode if scripted else "",
        "OPENCODE_DIAGNOSTIC_TASK": cell["task"] if scripted else "",
        "OPENCODE_LIVE_APPROVED": "yes" if mode == "live" else "no",
        "OPENCODE_AUTH_ONLY": "1" if mode == "auth" else "0",
        "OPENCODE_ACTIVE_SECONDS": "1500",
    }
    if scripted:
        env.pop("OPENCODE_LIVE_PROFILE", None)
    else:
        env["OPENCODE_LIVE_PROFILE"] = str(profile.resolve())
    return env
