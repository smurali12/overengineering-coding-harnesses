"""Actual production adapter + real Harbor task, with existing auth-only inference blocks."""

import argparse
import fcntl
import json
import os
import subprocess
from pathlib import Path

from gate import validate_report, binding, evidence_checks, evidence_hashes, dispatch_evidence
from image_builder import controller_image
from protocol import ROOT, PROFILE, verify, harbor_command, harbor_environment


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--profile', type=Path, default=PROFILE)
    a = p.parse_args()
    if a.output.exists():
        p.error('Use a fresh diagnostic directory, outside production attempts')
    if a.output.resolve().is_relative_to((ROOT / 'runs/baseline').resolve()):
        p.error('Preflight output must be separate from production attempts')
    manifest = json.loads((ROOT / 'protocol.json').read_text())
    verify(manifest)
    subprocess.run(['docker', 'info'], check=True, stdout=subprocess.DEVNULL)
    a.output.mkdir(parents=True)
    output = a.output.resolve()
    parent = output
    reports = []
    with (a.profile / '.native-live-smoke.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for cell in manifest['cells'][:2]:
            output = parent / cell['model']
            output.mkdir()
            (output / 'preflight-manifest.json').write_text(json.dumps(
                {
                    'cohort': 'production_adapter_no_inference_validation',
                    'cell': cell,
                    'inference_authorized': False,
                    'active_seconds': 1500,
                },
                indent=2,
            ) + '\n')
            with controller_image(output) as image:
                env = harbor_environment(cell, image, mode="auth", profile=a.profile)
                command = harbor_command(cell, output)
                with (output / 'harbor.log').open('wb') as log:
                    process = subprocess.run(
                        command,
                        cwd=ROOT,
                        env=env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
            results = list((output / 'harbor').glob('*/*/result.json'))
            if len(results) != 1:
                raise RuntimeError(f'Expected one diagnostic trial; inspect {output}')
            result = json.loads(results[0].read_text())
            agent = results[0].parent / 'agent'
            resolution = json.loads((agent / 'container-resolution.json').read_text()) if (agent / 'container-resolution.json').exists() else {}
            identities = json.loads((agent / 'controller-identities.json').read_text()) if (agent / 'controller-identities.json').exists() else {}
            evidence = dispatch_evidence(agent)
            cleanup = json.loads((agent / 'controller-cleanup.json').read_text()) if (agent / 'controller-cleanup.json').exists() else {}
            task = resolution.get('container_id')
            task_removed = False
            if task:
                from agent import resolve_docker_endpoint
                endpoint = resolve_docker_endpoint(os.environ.copy())
                remaining = subprocess.check_output(
                    ['docker', '--host', endpoint, 'ps', '-aq', '--no-trunc', '--filter', f'id={task}'],
                    text=True,
                ).splitlines()
                task_removed = task not in remaining
            checks = {
                'harbor_process_success': process.returncode == 0,
                'no_agent_exception': result.get('exception_info') is None,
                'designated_task_resolved': bool(task) and identities.get('task') == task and (resolution.get('running') is True),
                **evidence_checks(agent, cell),
                'no_inference_dispatch': evidence == 'verified_zero',
                'controller_broker_removed': cleanup.get('all_removed') is True,
                'task_removed': task_removed,
            }
            record = {
                'status': 'PASS' if all(checks.values()) else 'FAIL',
                'checks': checks,
                'dispatch_evidence': evidence,
                'cell': cell,
                'evidence': evidence_hashes(output),
                'scientific_model_observation': False,
                'verifier_reward_diagnostic_only': (result.get('verifier_result') or {}).get('rewards'),
                'exception': result.get('exception_info'),
                'artifacts': str(output),
            }
            (output / 'preflight-result.json').write_text(json.dumps(record, indent=2) + '\n')
            print(json.dumps(record, indent=2))
            reports.append(record)
        summary = {
            'status': 'PASS' if all((x['status'] == 'PASS' for x in reports)) else 'FAIL',
            'binding': binding(ROOT, a.profile),
            'reports': reports,
            'scientific_model_observation': False,
        }
        (parent / 'preflight-result.json').write_text(json.dumps(summary, indent=2) + '\n')
        if summary['status'] != 'PASS':
            raise SystemExit(1)
        validate_report(parent / 'preflight-result.json', binding(ROOT, a.profile), manifest)
if __name__ == '__main__':
    main()
