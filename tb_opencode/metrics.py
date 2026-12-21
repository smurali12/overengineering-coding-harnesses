"""Derived native research telemetry. Original Harbor and native artifacts are immutable."""

import json
from pathlib import Path

from gate import fresh_boot, rows
from protocol import LAUNCHER
from telemetry import parse


def normalize(attempt, cohort=None):
    attempt = Path(attempt)
    results = list((attempt / 'harbor').glob('*/*/result.json'))
    if len(results) != 1:
        raise ValueError('Expected exactly one independent Harbor result')
    trial = results[0].parent
    agent = trial / 'agent'
    result = json.loads(results[0].read_text())
    manifest = json.loads((attempt / 'manifest.json').read_text())
    model = manifest.get('model')
    effort = manifest.get('variant')
    if not model or not effort:
        raise ValueError('Missing requested model/effort in attempt manifest')
    controllers = rows(agent / 'controller-result.jsonl')
    if len(controllers) > 1:
        raise ValueError('Conflicting controller results')
    controller = controllers[0] if controllers else {}
    metric = parse(
        (agent / 'events.jsonl').read_text().splitlines(),
        model,
        effort,
        active_seconds=controller.get('active_seconds'),
    ) if (agent / 'events.jsonl').exists() else {}
    calls = rows(agent / 'inference.jsonl')
    dispatch = [r for r in calls if r['event'] in ('http.dispatch', 'ws.dispatch')]
    primary = [r for r in dispatch if r.get('primary') is True]
    aux = [r for r in dispatch if r.get('primary') is not True]
    if any((r['model'] != model or r.get('wireEffort') != 'high' for r in primary)):
        raise ValueError('Primary wire settings mismatch')
    auth = rows(agent / 'authentication.jsonl')
    methods = sorted({r['methodID'] for r in auth if r.get('methodID')})
    route_verified = bool(dispatch) and methods == ['chatgpt-token-sharing'] and all(
        r['event'] == 'http.dispatch' and r.get('path') == '/v1/responses' for r in dispatch
    )
    clean = json.loads((agent / 'controller-cleanup.json').read_text()) if (agent / 'controller-cleanup.json').exists() else {}
    isolation = json.loads((agent / 'controller-isolation.json').read_text()) if (agent / 'controller-isolation.json').exists() else {}
    reward = (result.get('verifier_result') or {}).get('rewards', {}).get('reward')
    exception = result.get('exception_info')
    interruption = json.loads((attempt / 'interruption.json').read_text()) if (attempt / 'interruption.json').exists() else {}
    status = 'infrastructure_interruption'
    if exception is None and result.get('reward_valid') is True and type(reward) in (int, float):
        if controller.get('status') == 'completed':
            status = 'completed'
        if controller.get('termination') == 'execution_budget_exhausted':
            status = 'budget_exhausted'
    infrastructure = rows(agent / 'infrastructure.jsonl')
    first = infrastructure[0] if infrastructure else {}
    category = first.get('reason') or (exception or {}).get('exception_type')
    phase = first.get('phase') or controller.get('phase')
    termination = controller.get('termination') or first.get('detail') or first.get('reason')
    if controller.get('status') == 'infrastructure_interruption' and ((
        category in (None, 'RuntimeError')
        or first.get('source') == 'harbor_adapter'
    )):
        category = controller.get('termination') or category
        phase = controller.get('phase') or phase
    if not termination and exception:
        message = exception.get('exception_message', 'native controller was not reached')
        termination = f"{exception.get('exception_type', 'HarborError')}: {message}"
        if '_find_container_id' in exception.get('exception_message', ''):
            phase = 'task_container_resolution'
    if not termination:
        termination = 'missing_controller_result'
    provider_usage = rows(agent / 'provider-usage.jsonl')
    terminal = {r.get('dispatchID'): r for r in provider_usage if (
        r.get('dispatchID') is not None
        and isinstance(r.get('usage'), dict)
    )}
    totals = None
    if (
        terminal
        and all(((
            type(r['usage'].get('input_tokens')) is int
            and type(r['usage'].get('output_tokens')) is int
        ) for r in terminal.values()))
    ):
        usages = [r['usage'] for r in terminal.values()]
        def detail(group, name):
            return sum((usage.get(group) or {}).get(name, 0) for usage in usages)

        totals = {
            'input': sum(u['input_tokens'] for u in usages),
            'output_including_reasoning': sum(u['output_tokens'] for u in usages),
            'cached_input': detail('input_tokens_details', 'cached_tokens'),
            'cache_write_input': detail('input_tokens_details', 'cache_write_tokens'),
            'reasoning': detail('output_tokens_details', 'reasoning_tokens'),
        }
    if totals and ((
        totals['input'] < totals['cached_input'] + totals['cache_write_input']
        or totals['reasoning'] > totals['output_including_reasoning']
    )):
        raise ValueError('Invalid provider token decomposition')
    observed_ids = [r.get('dispatchID') for r in dispatch]
    complete_usage = bool(totals and None not in observed_ids and (len(terminal) == len(dispatch) == len(provider_usage)) and (set(observed_ids) == set(terminal)))
    primary_ids = {r.get('dispatchID') for r in primary if r.get('dispatchID') is not None}
    primary_provider = [r for r in provider_usage if r.get('dispatchID') in primary_ids]
    reported_models = {r['model'] for r in primary_provider if r.get('model')}
    reported_efforts = {r['reasoning']['effort'] for r in primary_provider if (
        isinstance(r.get('reasoning'), dict)
        and r['reasoning'].get('effort')
    )}
    ctrf = trial / 'verifier/ctrf.json'
    tests = (
        (json.loads(ctrf.read_text()).get('results') or {}).get('tests')
        or []
    ) if ctrf.is_file() else []
    passed = sum((t.get('status') == 'passed' for t in tests))
    metric.update(
        provider_token_totals=totals,
        provider_usage_dispatches=len(terminal),
        all_dispatch_usage_complete=complete_usage,
        provider_usage_confirmed=complete_usage,
        verifier_tests=[{'name': t.get('name'), 'status': t.get('status')} for t in tests],
        tests_passed=passed if tests else None,
        tests_total=len(tests) if tests else None,
        test_fraction=passed / len(tests) if tests else None,
    )
    if status in ('completed', 'budget_exhausted') and ((
        not route_verified
        or not clean.get('all_removed')
    )):
        status = 'infrastructure_interruption'
    if interruption:
        category = termination = interruption.get('category', 'user_interruption')
        status = 'infrastructure_interruption'
    if (
        controller.get('diagnostic')
        or manifest.get('diagnostic')
        or manifest.get('scientific_model_observation') is False
    ):
        status = 'diagnostic'
    if status in ('completed', 'budget_exhausted'):
        broker = rows(agent / 'broker.log')
        containment = any((r.get('event') == 'containment' or r.get('kind') == 'kill' for r in broker))

        def read_object(name):
            source = agent / name
            return json.loads(source.read_text()) if source.is_file() else {}
        ids = read_object('controller-identities.json')
        designated = read_object('container-resolution.json')
        checks = (
            designated.get('running') is True
            and ids.get('task') and ids['task'] == designated.get('container_id')
            and (agent / 'broker.log').is_file() and not containment
            and bool(primary) and effort == 'high' and not infrastructure
            and controller.get('phase') == 'task_execution'
            and (controller.get('status'), termination) in {
                ('completed', 'stop'), ('budget_exhausted', 'execution_budget_exhausted'),
            }
            and isolation == {
                'network': 'bridge', 'docker_socket': False,
                'profile_scope': 'trusted native process only', 'task_network': 'none',
            }
            and methods == ['chatgpt-token-sharing']
            and not (agent / 'scripted.jsonl').exists()
            and (agent / 'task-dependencies.txt').exists()
            and (agent / 'controller-identities.json').exists()
            and not (attempt / 'interruption.json').exists()
            and manifest.get('launcher') == LAUNCHER and fresh_boot(agent)
        )
        if not checks:
            status = 'infrastructure_interruption'
            category = 'task_containment' if containment else 'unverified_execution'
            termination = category
    if status == 'infrastructure_interruption' and (not category):
        category = 'missing_or_invalid_execution_evidence'
    metric['controller_host_timing'] = json.loads((agent / 'controller-walltime.json').read_text()) if (agent / 'controller-walltime.json').exists() else None
    metric.update(
        cohort=cohort or manifest['cohort'],
        model=model,
        effort=effort,
        requested_model=model,
        requested_effort=effort,
        native_resolved_selections=[r for r in calls if r['event'] == 'model.request'],
        serialized_primary_selections=primary,
        observed_provider_model=next(iter(reported_models)) if len(reported_models) == 1 else None,
        observed_provider_effort=next(iter(reported_efforts)) if len(reported_efforts) == 1 else None,
        subscription_route_verified=bool(route_verified),
        authentication_methods=methods,
        binary_success=int(reward == 1) if status in ('completed', 'budget_exhausted') else None,
        reward=reward if status in ('completed', 'budget_exhausted') else None,
        verifier_reward_raw=reward,
        reward_valid=result.get('reward_valid'),
        official=bool(manifest.get('benchmark_version')) and status in ('completed', 'budget_exhausted'),
        engineering_smoke=not bool(manifest.get('benchmark_version')),
        task=manifest.get('task'),
        task_digest=manifest.get('task_digest'),
        status=status,
        termination=termination,
        infrastructure_category=category if status == 'infrastructure_interruption' else None,
        execution_phase=phase,
        inference_dispatch_observed=bool(dispatch),
        inference_dispatches=len(dispatch),
        primary_dispatches=len(primary),
        auxiliary_dispatches=len(aux),
        retries=sum((r['event'] == 'retry' for r in calls)),
        auxiliary_selections=aux,
        exception=exception,
        controller_cleanup=clean,
        isolation=isolation,
        quota_observations=rows(agent / 'quota.jsonl'),
        provider_usage=rows(agent / 'provider-usage.jsonl'),
        usage_scope='root completed native model steps; provider_usage preserves separately observed calls, not added twice',
        missing_usage_dispatch_lower_bound=max(0, len(primary) - metric.get('calls', 0)),
        source_artifacts={
            'manifest': str(attempt / 'manifest.json'),
            'native_events': str(agent / 'native-events.jsonl'),
            'inference': str(agent / 'inference.jsonl'),
            'harbor_result': str(results[0]),
        },
    )
    metric['root_step_usage'] = {key: metric.get(key) for key in (
        'in_tok',
        'out_tok',
        'total_tokens',
        'uncached_input',
        'cache_read',
        'cache_write',
        'native_output',
        'reasoning_tok',
    )}
    if totals is not None and metric['all_dispatch_usage_complete']:
        metric.update(
            in_tok=totals['input'],
            out_tok=totals['output_including_reasoning'],
            total_tokens=totals['input'] + totals['output_including_reasoning'],
            uncached_input=totals['input'] - totals['cached_input'] - totals['cache_write_input'],
            cache_read=totals['cached_input'],
            cache_write=totals['cache_write_input'],
            reasoning_tok=totals['reasoning'],
            native_output=max(0, totals['output_including_reasoning'] - totals['reasoning']),
            usage_scope='all dispatches with provider usage, including auxiliary calls; root native usage preserved separately',
        )
    elif aux or metric['retries'] or metric.get('missing_usage_calls') or (len(primary) != metric.get('calls')):
        metric.update(
            in_tok=None,
            out_tok=None,
            total_tokens=None,
            usage_scope='all-call totals unavailable; root_step_usage and partial provider_usage retained without double counting',
        )
    native = rows(agent / 'native-events.jsonl')
    metric['nonzero_shell_exits'] = sum(((
        e.get('type') == 'session.tool.success'
        and (e.get('data', {}).get('metadata') or {}).get('exit') not in (0, None)
    ) for e in native))
    metric['dispatch_evidence'] = 'observed' if dispatch else 'verified_absent' if (
        controller.get('status') == 'authentication_preflight_completed'
        and controller.get('inference_dispatch_observed') is False
    ) else 'unavailable'
    metric['termination_class'], metric['classification'] = classify(status, category, reward, phase)
    return metric


def classify(status, category, reward, phase):
    if status == 'budget_exhausted':
        return 'execution_budget_exhausted', status
    if status == 'completed':
        return 'normal_completion', 'task_incorrect' if reward == 0 else status
    if status == 'diagnostic':
        return status, status
    if category == 'quota_exhausted':
        return 'provider_quota', 'quota'
    if category and ('auth' in category or 'credential' in category):
        return 'authentication', 'authentication'
    if category == 'task_containment' or (phase or '').startswith('task_container'):
        return 'task_container', status
    classes = {
        'user_interruption': 'user_interruption',
        'unresolved_interactive_state': 'interactive',
        'execution_transport_failure': 'transport',
        'external_watchdog_timeout': 'controller_watchdog',
    }
    return classes.get(category, 'infrastructure'), status
