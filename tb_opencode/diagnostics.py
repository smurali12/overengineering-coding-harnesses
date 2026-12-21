"""Synthetic provider, real Harbor diagnostics. No live flag, profile or network in the controller."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from gate import rows, sha, evidence_hashes, fresh_boot
from image_builder import controller_image
from protocol import ROOT, verify, harbor_command, harbor_environment

MATRIX = [('sustained', i) for i in range(4)] + [('quota', 1), ('transport', 2), ('budget', 3)]


def load(p):
    return json.loads(p.read_text())


def write(p, data):
    p.write_text(json.dumps(data, indent=2) + '\n')


def observations(events):
    successes = {e['data']['id']: e['data'] for e in events if e['type'] == 'session.tool.success'}
    failures = {e['data']['id']: e['data']['error']['type'] for e in events if e['type'] == 'session.tool.failed'}

    def meta(i):
        return successes.get(f'diag-{i}-0', {}).get('metadata', {})

    def content(i):
        return ' '.join((x.get('text', '') for x in successes.get(f'diag-{i}-0', {}).get('content', [])))
    return {
        'completed_tools': (
            len(successes) == 20
            and set(failures) == {'diag-10-0', 'diag-13-0', 'diag-14-0'}
        ),
        'parallel_search': all((f'diag-1-{i}' in successes for i in range(3))),
        'modifications': 'BEFORE' in content(5) and 'AFTER' in content(8) and ('AFTER' in content(9)),
        'grep': meta(7).get('matches') == 1,
        'exit_recovery': meta(11).get('exit') == 7 and 'RECOVERED' in content(12),
        'question_and_permission': (
            failures.get('diag-14-0') == 'permission.rejected'
            and 'diag-13-0' in failures
        ),
        'timeout_background': meta(15).get('status') == 'running' and 'BACKGROUND_OK' in content(16),
        'isolation_probe': 'ISOLATED' in content(17),
        'shell_final': 'FINAL_OK' in content(19) and meta(19).get('exit') == 0,
        'normal_stop': (
            sum((e['type'] == 'session.step.ended' for e in events)) == 20
            and any(((
                e['type'] == 'session.step.ended'
                and e['data']['finish'] == 'stop'
            ) for e in events))
        ),
    }


def inspect_case(folder, mode, cell):
    result, = (folder / 'harbor').glob('*/*/result.json')
    agent = result.parent / 'agent'
    trial = load(result)
    terminal, = rows(agent / 'controller-result.jsonl')
    identities = load(agent / 'controller-identities.json')
    isolation = load(agent / 'controller-isolation.json')
    broker = rows(agent / 'broker.log')
    calls = [r for r in rows(agent / 'inference.jsonl') if r['event'].endswith('.dispatch')]
    simulated = rows(agent / 'scripted.jsonl')
    interactions = rows(agent / 'interactions.jsonl')
    expected = {
        'sustained': 'stop',
        'transport': 'execution_transport_failure',
        'quota': 'quota_exhausted',
        'budget': 'execution_budget_exhausted',
    }[mode]
    expected_state = {
        'sustained': 'completed',
        'budget': 'budget_exhausted',
    }.get(mode, 'infrastructure_interruption')
    expected_driver = sha(ROOT / 'backend/container-process.py')
    check = {
        'fresh_attempt_boot': fresh_boot(agent),
        'driver_digest': expected_driver in (agent / 'task-dependencies.txt').read_text(),
        'mode': (
            terminal.get('diagnostic') == mode
            and load(folder / 'manifest.json') == dict(
                **cell,
                variant='high',
                cohort='diagnostic',
                diagnostic=mode,
                scientific_model_observation=False,
            )
        ),
        'task_binding': load(agent / 'container-resolution.json')['container_id'] == identities['task'],
        'task_isolation': load(agent / 'task-isolation.json') == dict(
            network='none',
            privileged=False,
            profile_mounted=False,
        ),
        'synthetic_controller': isolation == dict(
            network='none',
            docker_socket=False,
            profile_scope='synthetic only',
            task_network='none',
        ),
        'cleanup': (
            load(agent / 'controller-cleanup.json')['all_removed']
            and load(folder / 'teardown.json') == {'task_removed': True}
        ),
        'terminal': terminal['status'] == expected_state and terminal['termination'] == expected and (terminal['phase'] == 'task_execution'),
        'primary_only': (
            len(calls) == len(simulated) == (20 if mode == 'sustained' else 1)
            and all((r['primary'] and r['model'] == cell['model'] and (r['wireEffort'] == 'high') and (r['path'] == '/v1/responses') for r in calls))
        ),
        'harbor_exception': (trial.get('exception_info') is not None) == (expected_state == 'infrastructure_interruption'),
        'independent_grading': type(((
            (trial.get('verifier_result') or {}).get('rewards')
            or {}
        )).get('reward')) in (int, float),
        'no_emergency_kill': not any(((
            r.get('kind') == 'kill'
            or r['event'] == 'containment'
        ) for r in broker)),
    }
    if mode == 'sustained':
        check.update(observations(rows(agent / 'native-events.jsonl')))
        check.update(
            tool_inventory=all(((
                r.get('tools_sha256')
                and r.get('toolNames') == obs['tools']
            ) for r, obs in zip(calls, simulated))),
            replay=load(agent / 'legacy-reproduction.json') == dict(missing_rg=True, verify=125),
            valid_verifier=trial.get('reward_valid') is True,
            broker_search=sum(((
                r.get('operationType') == 'search'
                and r.get('code') == 0
            ) for r in broker)) >= 3,
            decisions=[r['decision'] for r in interactions] == ['cancel', 'reject'],
            telemetry=len(rows(agent / 'provider-usage.jsonl')) == 20,
            matched_dispatches={x['dispatchID'] for x in calls} == {x['dispatchID'] for x in rows(agent / 'provider-usage.jsonl')},
            full_operation_audit={r['request'] for r in broker if r['event'] == 'operation_dispatched'} == {r['request'] for r in broker if r['event'] == 'operation_finished'},
        )
    elif mode == 'budget':
        check.update(
            deadline=11.9 <= terminal['active_seconds'] < 37,
            valid_verifier=trial.get('reward_valid') is True,
            cancellation=(
                any((r.get('kind') == 'cancel' and r.get('code') == 0 for r in broker))
                and any((r.get('kind') == 'verify' and r.get('code') == 0 for r in broker))
            ),
        )
    else:
        check.update(prompt_stop=terminal['active_seconds'] < 30)
    return check


def summarize(parent, manifest):
    results = []
    for mode, i in MATRIX:
        cell = manifest['cells'][i]
        folder = parent / (mode + '-' + cell['cell'])
        checks = inspect_case(folder, mode, cell)
        results.append(dict(mode=mode, cell=cell, checks=checks, evidence=evidence_hashes(folder)))
    return dict(
        scientific_model_observation=False,
        launcher=sha(ROOT / 'release.json'),
        cases=results,
        status='PASS' if all((all(r['checks'].values()) for r in results)) else 'FAIL',
    )


def validate(path, manifest):
    report = load(path)
    if report.get('status') != 'PASS' or report != summarize(path.resolve().parent, manifest):
        raise RuntimeError('Missing, stale or failed deterministic production acceptance')


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', required=True, type=Path)
    out = p.parse_args().output.resolve()
    if out.is_relative_to(ROOT / 'runs/baseline'):
        p.error('Diagnostics must be separate')
    manifest = load(ROOT / 'protocol.json')
    verify(manifest)
    subprocess.run(['docker', 'info'], check=True, stdout=subprocess.DEVNULL)
    out.mkdir(parents=True)
    with controller_image(out) as image:
        for mode, i in MATRIX:
            cell = manifest['cells'][i]
            folder = out / (mode + '-' + cell['cell'])
            folder.mkdir()
            write(
                folder / 'manifest.json',
                dict(
                    **cell,
                    variant='high',
                    cohort='diagnostic',
                    diagnostic=mode,
                    scientific_model_observation=False,
                ),
            )
            env = harbor_environment(cell, image, mode=mode)
            with (folder / 'harbor.log').open('wb') as log:
                proc = subprocess.run(
                    harbor_command(cell, folder),
                    env=env,
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            agent, = (folder / 'harbor').glob('*/*/agent')
            task = load(agent / 'container-resolution.json')['container_id']
            after = subprocess.check_output(
                ['docker', 'ps', '-aq', '--no-trunc', '--filter', 'id=' + task],
                text=True,
            )
            write(folder / 'teardown.json', dict(task_removed=task not in after.splitlines()))
            checks = inspect_case(folder, mode, cell)
            if proc.returncode and mode in ('sustained', 'budget'):
                raise RuntimeError(f'Harbor exited {proc.returncode} in {folder}')
            print(folder.name, 'failed checks', [k for k, v in checks.items() if not v], flush=True)
    report = summarize(out, manifest)
    path = out / 'acceptance.json'
    write(path, report)
    validate(path, manifest)
    print('PASS', path)
if __name__ == '__main__':
    main()
