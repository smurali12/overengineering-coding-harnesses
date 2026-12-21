"""Normalize a single OpenCode V2 JSONL stream without copying transcript text."""

import json
from collections import Counter


def counter(value):
    if type(value) is not int or value < 0:
        raise ValueError('Invalid or missing token counter')
    return value


def parse(lines, requested_model, effort, *, active_seconds=None):
    counts = Counter()
    sessions = set()
    steps = {}
    starts = {}
    tools = {}
    times = []
    for index, line in enumerate(lines, 1):
        if not line.strip():
            continue
        event = json.loads(line)
        kind = event['type']
        counts[kind] += 1
        session = event.get('sessionID')
        if session:
            sessions.add(session)
        timestamp = event.get('timestamp')
        if isinstance(timestamp, (int, float)):
            times.append(timestamp)
        part = event.get('part') or {}
        if kind == 'step_start':
            key = part['messageID']
            if key in starts:
                raise ValueError('Repeated step start')
            starts[key] = timestamp
        elif kind == 'step_finish':
            key = part['messageID']
            if key in steps or key not in starts:
                raise ValueError('Duplicate or unmatched step finish')
            usage = part.get('tokens')
            row = dict(
                line=index,
                start_ms=starts[key],
                finish_ms=timestamp,
                finish_reason=part.get('reason'),
                reported_cost=part.get('cost'),
                usage_available=usage is not None,
            )
            if usage is not None:
                row['raw_native_usage'] = usage
                row.update(
                    uncached_input=counter(usage.get('input')),
                    cache_read=counter(usage['cache'].get('read')),
                    cache_write=counter(usage['cache'].get('write')),
                    native_output=counter(usage.get('output')),
                    reasoning_tok=counter(usage.get('reasoning')),
                )
            steps[key] = row
        elif kind == 'tool_use':
            key = part.get('partID') or part['id']
            state = part.get('state') or {}
            tools[key] = dict(line=index, tool=part.get('tool'), status=state.get('status'))
    if len(sessions) != 1:
        raise ValueError('Expected exactly one observed session')
    finished = list(steps.values())
    available = [row for row in finished if row['usage_available']]
    usage_keys = ('uncached_input', 'cache_read', 'cache_write', 'native_output', 'reasoning_tok')
    totals = {key: sum((row[key] for row in available)) if available else None for key in usage_keys}
    input_tokens = sum((totals[k] for k in usage_keys[:3])) if available else None
    # Pinned SessionUsage.tokens stores visible output separately from reasoning.
    output_tokens = totals['native_output'] + totals['reasoning_tok'] if available else None
    costs = [row['reported_cost'] for row in finished]
    final = finished[-1]['finish_reason'] if finished else None
    return dict(
        cohort='opencode-native-smoke',
        model=requested_model,
        effort=effort,
        observed_provider_model=None,
        observed_provider_effort=None,
        subscription_route_verified=None,
        official=0,
        reward=None,
        frac=None,
        calls=len(finished),
        call_count_scope='visible_completed_model_steps',
        started_steps=len(starts),
        unfinished_steps=len(starts) - len(steps),
        missing_usage_calls=len(finished) - len(available),
        tool_calls=len(tools),
        shell_actions=sum((t['tool'] in {'shell', 'bash'} for t in tools.values())),
        failed_tool_events=sum((t['status'] in {'error', 'failed'} for t in tools.values())),
        stop=final,
        error_events=counts['error'],
        active_seconds=active_seconds,
        event_span_seconds=(max(times) - min(times)) / 1000 if len(times) > 1 else None,
        in_tok=input_tokens,
        out_tok=output_tokens,
        total_tokens=input_tokens + output_tokens if available else None,
        **totals,
        reported_cost=sum(costs) if (
            costs
            and all((isinstance(c, (int, float)) for c in costs))
        ) else None,
        output_accounting='native_output_excludes_reasoning; out_tok=native_output+reasoning_tok',
        event_counts=dict(counts),
        steps=finished,
        tools=list(tools.values()),
    )
