"""Frozen four-cell native OpenCode baseline. Preview by default; no inference without --run."""

import argparse
import fcntl
import json
import os
import signal
import subprocess
import time
from pathlib import Path

from diagnostics import validate as validate_acceptance
from gate import binding, validate_report, sha
from image_builder import controller_image
from metrics import normalize
from protocol import ROOT, PROFILE, LAUNCHER, verify, harbor_command, harbor_environment


def checkpoint(path, value):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as file:
        json.dump(value, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def scored_attempt(cell, output):
    folder = output / cell['cell']
    accepted = []
    for attempt in sorted(folder.glob('attempt-*')):
        if (attempt / 'review-required.json').exists():
            raise RuntimeError(f'Unreconciled attempt: {attempt}')
        saved = attempt / 'research-metrics.json'
        prior = json.loads(saved.read_text()) if saved.is_file() else {}
        trial_paths = list(attempt.glob('harbor/*/*/result.json'))
        try:
            metrics = normalize(attempt)
        except (ValueError, OSError, KeyError, json.JSONDecodeError) as error:
            if trial_paths or prior.get('official'):
                raise RuntimeError(f'Unreconciled result: {attempt}') from error
            continue
        identity = ('reward', 'model', 'task_digest', 'status')
        if prior.get('official') and (
            not metrics['official'] or any(prior.get(k) != metrics.get(k) for k in identity)
        ):
            raise RuntimeError(f'Conflicting prior score: {attempt}')
        if metrics['official']:
            fields = ('model', 'task_digest', 'task', 'effort')
            if any(metrics.get(k) != cell[k] for k in fields if k in cell):
                raise RuntimeError(f'Conflicting cell identity: {attempt}')
            config = json.loads((attempt / 'manifest.json').read_text())
            if (
                any(config.get(k) != v for k, v in cell.items())
                or config.get('launcher') != LAUNCHER
                or config.get('execution_backend') != 'execution-backend-v3'
                or config.get('freeze_sha256') != sha(ROOT / 'release.json')
            ):
                raise RuntimeError(f'Cannot pool different execution protocols: {attempt}')
            accepted.append((attempt, metrics))
    if len(accepted) > 1:
        raise RuntimeError(f'Duplicate scored attempts: {folder}')
    return accepted[0] if accepted else None


def scheduled(manifest, output):
    remaining = []
    for c in manifest['cells']:
        complete = output / c['cell'] / 'complete.json'
        scored = scored_attempt(c, output)
        if complete.exists():
            if scored is None:
                raise RuntimeError(f'Inconsistent checkpoint: {complete}')
            attempt, metrics = scored
            saved = json.loads(complete.read_text())
            if (
                saved.get('attempt') != attempt.name
                or saved.get('reward') != metrics['reward']
                or saved.get('status') != metrics['status']
            ):
                raise RuntimeError(f'Checkpoint mismatch: {complete}')
        if scored is None:
            remaining.append(c)
    return remaining


def recover_checkpoints(manifest, output):
    for cell in manifest['cells']:
        complete = output / cell['cell'] / 'complete.json'
        if not complete.exists():
            recovered = scored_attempt(cell, output)
            if recovered:
                attempt, metrics = recovered
                checkpoint(
                    complete,
                    {
                        'attempt': attempt.name,
                        'reward': metrics['reward'],
                        'status': metrics['status'],
                        'recovered_from_raw_artifacts': True,
                    },
                )


def ensure_no_surviving_attempt(cell):
    for path in [
        *cell.glob('attempt-*/harbor/*/*/agent/controller-identities.json'),
        *cell.glob('attempt-*/harbor/*/*/agent/container-resolution.json'),
    ]:
        for identifier in json.loads(path.read_text()).values():
            if isinstance(identifier, str) and len(identifier) == 64:
                rows = subprocess.check_output(
                    ['docker', 'ps', '-aq', '--no-trunc', '--filter', f'id={identifier}'],
                    text=True,
                ).splitlines()
                if identifier in rows:
                    raise RuntimeError(f'Interrupted attempt container still exists; inspect {path} before fresh recovery')


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=ROOT / 'runs/baseline')
    p.add_argument('--profile', type=Path, default=PROFILE)
    p.add_argument('--run', action='store_true')
    p.add_argument('--resume', action='store_true')
    p.add_argument('--preflight', type=Path)
    p.add_argument('--acceptance', type=Path)
    a = p.parse_args()
    manifest = json.loads((ROOT / 'protocol.json').read_text())
    verify(manifest)
    remaining = scheduled(manifest, a.output)
    if a.preflight:
        validate_report(a.preflight, binding(ROOT, a.profile), manifest)
    if a.acceptance:
        validate_acceptance(a.acceptance, manifest)
    if not a.run:
        if a.resume:
            frozen = a.output / 'frozen-manifest.json'
            if (
                not frozen.is_file()
                or json.loads(frozen.read_text()) != {
                    'digest': sha(ROOT / 'protocol.json'),
                    'manifest': manifest,
                }
            ):
                raise RuntimeError('Resume manifest mismatch')
        print(json.dumps(
            {
                'backend': 'execution-backend-v3',
                'launcher': LAUNCHER,
                'evidence_validated': bool(a.preflight and a.acceptance),
                'inference_authorized': False,
                'validated_manifest': dict(manifest, execution_backend='execution-backend-v3'),
                'scheduled_cells': remaining,
            },
            indent=2,
        ))
        return
    if not a.preflight or not a.acceptance:
        p.error('--run requires both --preflight and --acceptance')
    validate_acceptance(a.acceptance, manifest)
    validate_report(a.preflight, binding(ROOT, a.profile), manifest)
    if a.output.exists() and (not a.resume):
        p.error('Existing run requires --resume')
    if a.output.exists() and a.resume and (not (a.output / 'frozen-manifest.json').exists()):
        p.error("Resume requires this runner's frozen manifest; refusing an unrelated directory")
    a.output.mkdir(parents=True, exist_ok=True)
    digest = sha(ROOT / 'protocol.json')
    saved = a.output / 'frozen-manifest.json'
    if saved.exists() and json.loads(saved.read_text()) != {'digest': digest, 'manifest': manifest}:
        raise RuntimeError('Resume manifest mismatch')
    if not saved.exists():
        checkpoint(saved, {'digest': digest, 'manifest': manifest})
    with (a.output / 'runner.lock').open('w') as lock, (a.profile / '.native-live-smoke.lock').open('w') as profile_lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(profile_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if subprocess.check_output(['harbor', '--version'], text=True).strip() != '0.28.0':
            raise RuntimeError('Harbor version mismatch')
        validate_report(a.preflight, binding(ROOT, a.profile), manifest)
        validate_acceptance(a.acceptance, manifest)
        recover_checkpoints(manifest, a.output)
        remaining = scheduled(manifest, a.output)
        if not remaining:
            print('All four cells already scored; no inference scheduled')
            return
        subprocess.run(['docker', 'info'], check=True, stdout=subprocess.DEVNULL)
        build = a.output / ('build-' + str(time.time_ns()))
        build.mkdir()
        with controller_image(build) as image:
            for cell in remaining:
                verify(manifest)
                folder = a.output / cell['cell']
                folder.mkdir(exist_ok=True)
                ensure_no_surviving_attempt(folder)
                numbers = [int(x.name.split('-')[1]) for x in folder.glob('attempt-*') if x.is_dir()]
                attempt = folder / f'attempt-{max(numbers, default=0) + 1:04d}'
                attempt.mkdir()
                config = {
                    **manifest, **cell, 'launcher': LAUNCHER,
                    'freeze_sha256': sha(ROOT / 'release.json'),
                    'approval_evidence': [sha(a.acceptance), sha(a.preflight)],
                    'variant': 'high',
                }
                checkpoint(attempt / 'manifest.json', config)
                env = harbor_environment(cell, image, mode="live", profile=a.profile)
                command = harbor_command(cell, attempt)
                with (attempt / 'harbor.log').open('wb') as log:
                    process = subprocess.Popen(
                        command,
                        cwd=ROOT,
                        env=env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                    checkpoint(attempt / 'process.json', {'pid': process.pid, 'started_at': time.time()})
                    try:
                        process.wait()
                    except BaseException:
                        checkpoint(
                            attempt / 'interruption.json',
                            {'status': 'infrastructure_interruption', 'category': 'user_interruption'},
                        )
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=25)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                        raise
                try:
                    ensure_no_surviving_attempt(folder)
                    metrics = normalize(attempt)
                    if process.returncode and metrics['official']:
                        raise RuntimeError('Harbor process failed despite a score; reconcile before scheduling')
                except Exception as error:
                    checkpoint(
                        attempt / 'review-required.json',
                        {'status': 'infrastructure_interruption', 'category': type(error).__name__},
                    )
                    raise RuntimeError(f'Missing/invalid artifacts: {attempt}') from error
                checkpoint(attempt / 'research-metrics.json', metrics)
                if metrics['official']:
                    checkpoint(
                        folder / 'complete.json',
                        {
                            'attempt': attempt.name,
                            'reward': metrics['reward'],
                            'status': metrics['status'],
                        },
                    )
                    print(
                        cell['cell'],
                        cell['model'],
                        cell['task'],
                        'reward',
                        metrics['reward'],
                        flush=True,
                    )
                else:
                    checkpoint(
                        a.output / 'paused.json',
                        {
                            'cell': cell['cell'],
                            'attempt': attempt.name,
                            'termination': metrics['termination'],
                            'status': metrics['status'],
                            'phase': metrics.get('execution_phase'),
                            'category': metrics.get('infrastructure_category'),
                        },
                    )
                    raise RuntimeError(f"Paused [{metrics.get('infrastructure_category')} / {metrics.get('execution_phase')}]: {metrics['termination']}; retained {attempt}. Resume creates a fresh environment.")
        checkpoint(
            a.output / 'completed.json',
            {'completed': len(manifest['cells']), 'time': time.time()},
        )
if __name__ == '__main__':
    main()
