"""Observable activity in archived Codex sessions."""
from collections import Counter
import json
import re


def activity(trial):
    paths=list((trial/'native-controller/sessions').rglob('rollout-*.jsonl'))
    events=[json.loads(l) for f in paths for l in f.read_text().splitlines()]
    items=[x['payload'] for x in events if x['type']=='response_item']
    cases=[x for x in items if x.get('type') in ('custom_tool_call','function_call')]
    calls=Counter(x['name'] for x in cases)
    js=[x['input'] for x in cases if x['name']=='exec']
    completed=[x['payload']['item'] for x in events if x['payload'].get('type')=='item_completed']
    count=Counter(x['type'] for x in completed)
    # Only count explicit JS batches of tool invocations. Exclude e.g. Promise.all inside generated Bun sources.
    batches=sum(bool(re.search(r'Promise\.all(?:Settled)?\s*\(\s*\[\s*tools\.',s))
                and len(re.findall(r'\btools\.\w+\s*\(',s))>=2 for s in js)
    spans=[(x['payload'].get('started_at_ms'),x['payload'].get('completed_at_ms'))
           for x in events if x['payload'].get('item',{}).get('type')=='CommandExecution']
    overlap=None
    if all(isinstance(t,int) for span in spans for t in span):
        overlap=sum(max(a,c)<min(b,d) for i,(a,b) in enumerate(spans) for c,d in spans[:i])
    refs=Counter(y for s in js for y in re.findall(r'\btools\.(\w+)\s*\(',s))
    return dict(exec_calls=calls['exec'],other_calls=sum(calls.values())-calls['exec'],
        command_events=count['CommandExecution'],failed_commands=sum(x['type']=='CommandExecution'
        and x.get('status')=='failed' for x in completed),file_changes=count['FileChange'],
        shell_refs=refs['exec_command'],stdin_refs=refs['write_stdin'],patch_refs=refs['apply_patch'],
        batch_calls=batches,overlapping_command_pairs=overlap,
        repeated_exec_inputs=len(js)-len(set(js)))
