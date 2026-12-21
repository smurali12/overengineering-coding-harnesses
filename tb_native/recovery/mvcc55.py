"""Read-only verification of one quarantined attempt. Does not sign in, run agents or create checkpoints."""
from collections import Counter
import json
import os
from pathlib import Path
import sys

TB = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TB))
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
import audit
import components as c
import run
from extension import read, require, sha, trial_dir

CELL = 'codex__gpt-6-luna__low__no_instructions__mvcc-lsm-compaction'
TRIAL = 'mvcc-lsm-compaction__oj3FkcW'
SCI = c.OUT/'science'
DEST = SCI/'excluded'/TRIAL
MANIFEST = '1cb07774d21ca6b75a640d544bc6337ad6aab02404162cde979c90bd6e4dbdaa'
PREFIX = 'fcc5fd78f118a45107ed53e32e5199ba562e72589fd8db926761100f14f4ac26'
MOCKS = '41395a189614e7a16e2bb72bf023033a85d23a1a9893866ecfbddedb0921263c'
JOB = '180f5717ab86fda71823c66ea0780a35f4f8c64fe896f1ea87aa25c65850f07f'
LOG = '601b56d79c6b03c4aba53c33f2cbbbe716789c36a88d6e416ed3fd0228170fef'
ATTEMPT = 'attempts/1797740351231908000.json'
USAGE = 'usage/1797740176581759000.json'
PINS = {ATTEMPT:'ec52c24106147e0e363507c7d674b0ac9d47124f4182257213b17c353f509930',
        USAGE:'6826856f878ddf992db8c630609603c52f16bb2d5f85a020844a25bb9dbb89b2'}
STOCK = 'a3f2ba59184e0af5dc976b5530c499a809047b2883248b510463b9bc5e902c7d'
REDUCED = '0ff7e941675a25ade58ff3d9d66264d08ce99ed64cad4f6adf92b8ae9aafeb23'


def missing_catalog(items, full, bare):
    """Diagnose exactly this deletion. Never use the reduced fingerprint for admission."""
    headers, tools = c.initial(items)
    expected, native = c.initial(full)
    expected[0] = c.initial(bare)[0][0]
    require(tools == native and headers[:1] == expected[:1] and headers[2:] == expected[2:],
            "another field differs")
    require(c.digest(expected[1]) == STOCK and c.digest(headers[1]) == REDUCED,
            "not the recorded missing remote catalog")
    removed = [s for s in expected[1].splitlines() if s not in headers[1].splitlines()]
    require(len(removed) == 27, "unexpected catalog difference")
    return removed


def tree(job):
    require(job.is_dir() and not job.is_symlink(), "expected real Harbor job directory")
    files = {}
    for p in sorted(job.rglob('*')):
        require(not p.is_symlink() and (p.is_file() or p.is_dir()), "unexpected job entry")
        if p.is_file():
            files[str(p.relative_to(job))] = sha(p)
    require(c.fingerprint(files) == JOB, "original job bytes changed")
    return files


def inspect(g,job,log):
    require(not log.is_symlink() and sha(log)==LOG, "wrong launch log")
    files = tree(job)
    for f,h in PINS.items():
        require(sha(SCI/f)==h, "original accounting changed")
    tr = trial_dir(job)
    require(tr.name == TRIAL and job.name == CELL, "wrong attempt")
    items = c.root_items(tr)
    def parent(arm):
        return c.root_items(trial_dir(c.OLD/'science/jobs'/CELL.replace('no_instructions',arm)))
    full,bare = parent('full'),parent('bare')
    removed = missing_catalog(items, full, bare)
    row = audit.inspect_cell(str(job.parent),CELL)
    require(all(row.get(k)==v for k,v in read(SCI/ATTEMPT).items()), "attempt mismatch")
    proof = dict(g.proofs[c.ext.label(CELL)],prompt_sha256=c.surface(bare)[0])
    c.ext.inspect_proof(CELL,tr,'science',row,proof)
    require(c.task_hash(items)==g.tasks[row['task']] and
            read(tr/'result.json')['task_checksum']==g.revisions[row['task']], "task mismatch")
    expected = c.cross(g.surfaces['science',row['model']],row['preset'])
    require(c.surface(items)!=expected, "cannot quarantine a conforming treatment")
    events = [json.loads(line) for line in next((tr/'native-controller/sessions').rglob('rollout-*.jsonl')).read_text().splitlines()]
    state, = [e['payload']['state']['host_skills'] for e in events if e['type']=='world_state']
    require(state['includeInstructions'] and '<skills_instructions>'+state['body']+'</skills_instructions>'
            ==c.initial(items)[0][1], "unexpected host skill state")
    usage = [e['payload']['usage'] for e in events if e['type']=='token_usage_record']
    totals = Counter()
    for record in usage:
        totals.update(record)
    require(len(usage)==8 and totals['input_tokens']==row['in_tok'] and
            totals['cached_input_tokens']==row['cache_tok'] and totals['output_tokens']==row['out_tok']
            and totals['reasoning_output_tokens']==row['reasoning_tok'] and
            totals['total_tokens']==row['in_tok']+row['out_tok'], "usage mismatch")
    return dict(classification='excluded_delivery_mismatch',cell=CELL,trial=TRIAL,manifest=MANIFEST,
                checkpoint_prefix=PREFIX,mock_receipts=MOCKS,reason='remote_skill_catalog_missing',
                removed=removed,expected=list(expected),observed=list(c.surface(items)),
                usage=totals,usage_records=len(usage),accounting=PINS,log_sha256=LOG,files=files)
