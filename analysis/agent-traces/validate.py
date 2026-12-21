"""Offline validation, no third-party dependencies. Optional argument is the original RUNS.csv path."""
from pathlib import Path
import csv, json, re, sys, hashlib, math
from collections import Counter, defaultdict
assert __debug__, 'Run without -O'
D=Path(__file__).resolve().parent
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def rows(p):
 with p.open(newline='') as f:return list(csv.DictReader(f))
def safe(d,allowed):
 assert set(d)<=set(allowed.split())
def words(s,options):
 assert type(s)==str and s in options.split(), 'unexpected label'
def integer(i):return type(i)==int and 0<=i<=10**9
def flags(s,options):
 assert type(s)==list
 for t in s:words(t,options)
def unique(kvs):
 d=dict(kvs);assert len(d)==len(kvs);return d
def audit(data):
 safe(data,'assignment checks_by_ordinal flags events behavior')
 a=data['assignment']
 assert set(a)==set('study cohort model effort task config repetition attempt position controller budget_seconds official termination seconds tool_calls input_tokens cached_input output_tokens reasoning_tokens tokens usage_scope verifier_stage reward passed checks fraction'.split())
 for k,opts in {
 'study':'custom-sol codex-paired codex-crossed codex-transfer oc-baseline oc-persistence oc-phase2',
 'cohort':'pilot horizon sol_luna_components transfer baseline persistence primary supplementary',
 'model':'gpt-6-sol gpt-6.2-sol gpt-6-luna','effort':'low medium high',
 'task':'batched-eval-parity bun-sourcemap-leak cargo-flight-dispatch embedding-drift-monitor fin-saccr-rwa interleaved-vigenere mvcc-lsm-compaction ontology-kg-querying pretrain-shard-corruption rs-archive-clone session-window-debug telecom-entity-resolution wal-recovery-ordering',
 'config':'full bare no_instructions no_tools transfer_sol transfer_luna transfer_minimal native present absent toggle_p toggle_p_remove_q remove_q ALL R44 M24 V55 R44_M24',
 'termination':'completed stop done max_turns quota_stop protocol_error catalog_loss infrastructure execution_budget_exhausted',
 'usage_scope':'recorded partial completed_steps','verifier_stage':'behavior diagnostic gates'}.items():words(a[k],opts)
 if a['controller'] is not None:words(a['controller'],'codex-0.179.0 stream-recovery-v1 native-468-v1 opencode-2.5.1')
 assert type(a['official']) is bool and a['official']==(a['verifier_stage']!='diagnostic')
 for k in 'repetition attempt budget_seconds tool_calls input_tokens cached_input output_tokens reasoning_tokens tokens passed checks'.split():assert integer(a[k])
 assert a['repetition'] in (1,2) and a['attempt'] in (1,2,3)
 assert a['budget_seconds'] in (1500,2700,3600,5400,10800)
 assert a['position'] is None or integer(a['position'])
 assert type(a['seconds']) in (float,int) and 0<=a['seconds']<100000
 checks=data['checks_by_ordinal'];flags(checks,'passed failed skipped pending other')
 assert len(checks)==a['checks'] and checks.count('passed')==a['passed']
 if a['official']:assert a['reward']==int(a['checks']==a['passed'])
 else:assert a['reward'] is None
 if a['verifier_stage']=='behavior':assert math.isclose(a['fraction'],a['passed']/a['checks'],abs_tol=1e-10)
 else:assert a['fraction'] is None
 if a['verifier_stage']=='gates':assert (a['task'],a['reward'],a['passed'],a['checks'])==('wal-recovery-ordering',0,1,2)
 flags(data.get('flags',[]),'reviewed_retry unpaired_step_start catalog_loss stream_interruption possible_timing_overlap')
 b=data.get('behavior',{})
 safe(b,'batch_calls overlapping_command_pairs verification_commands test_commands assertion_commands build_checks post_edit_verification post_edit_zero_exit verification_nonzero repeated_verification verification_reruns failed_then_edit failed_then_retry retry_zero_exit parallel_verification_pairs unsupported_calls unsupported_js_refs router_rejections no_edit_unsolved incomplete_report unfinished_after_failed_check inference_dispatches retries unfinished_steps failed_tool_events nonzero_shell_exits')
 assert all(v is None or integer(v) for v in b.values())
 numbers='input_tokens cached_input output_tokens reasoning_tokens'.split()
 totals=Counter();events=Counter();issued=[];returned=[]
 for e in data['events']:
  safe(e,'event tool ordinal status finish input_tokens cached_input output_tokens reasoning_tokens offset_ms duration_ms exit_code tags repeat retry')
  words(e['event'],'plan gate finish tool tool_return no_command call_usage usage step_start command edit tool_unfinished')
  events[e['event']]+=1
  if 'status' in e:words(e['status'],'completed failed error')
  if 'finish' in e:words(e['finish'],'stop tool-calls')
  if 'tool' in e:words(e['tool'],'exec wait request_user_input_async shell read patch glob grep execute webfetch question')
  if 'tags' in e:flags(e['tags'],'test assertion build inspect search write_hint script')
  for k in ('repeat','retry'):
   if k in e:assert type(e[k]) is bool
  for k in ('ordinal','offset_ms','duration_ms'):
   if k in e:assert integer(e[k])
  if 'exit_code' in e:assert e['exit_code'] is None or (type(e['exit_code'])==int and -255<=e['exit_code']<=255)
  if e['event']=='tool' and 'ordinal'in e:issued.append(e['ordinal'])
  if e['event']=='tool_return':returned.append(e['ordinal'])
  for k in numbers:
   if k in e:
    assert e[k] is None or integer(e[k])
    if e[k]!=None:totals[k]+=e[k]
  if e['event'] in ('usage','call_usage'):
   assert all(k in e for k in numbers)
   if e['input_tokens']==None:assert a['usage_scope']=='partial'
 assert issued==list(range(1,len(issued)+1))==sorted(returned)
 assert events['tool']==a['tool_calls']
 for k in numbers:assert totals[k]==a[k]
 assert a['tokens']==a['input_tokens']+a['output_tokens'] and a['cached_input']<=a['input_tokens'] and a['reasoning_tokens']<=a['output_tokens']
 return events
def verify(baseline=None):
 index=rows(D/'manifest.csv')
 assert len(index)==436
 inventory=None
 if baseline:
  inventory=rows(baseline)
  assert len(inventory)==848
 paths=set();offsets=set();every=Counter();counts=Counter();groups=defaultdict(set);keys=set()
 for row in index:
  assert re.fullmatch('analysis/agent-traces/(listed|extensions|excluded)/[a-z0-9-]+/(row|trace)-[0-9]{4}\\.json',row['path'])
  p=D.parents[1]/row['path'];assert p not in paths and not p.is_symlink() and p.resolve().is_relative_to(D)
  paths.add(p);assert digest(p)==row['sha256']
  d=json.loads(p.read_text(),object_pairs_hook=unique);every.update(audit(d))
  a=d['assignment'];assert set(row)==set(a)|{'runs_row','path','events','sha256'}
  assert all(row[k]==('' if v is None else str(v)) for k,v in a.items())
  assert int(row['events'])==len(d['events']) and p.parent.name==a['study']
  ident=tuple(a[k] for k in ('study','model','task','effort','config','repetition','attempt'))
  assert ident not in keys;keys.add(ident)
  counts[(a['study'],a['official'])]+=1
  if a['official'] and a['study'].startswith('codex-'):
   groups[(a['cohort'],a['model'],a['effort'],a['task'])].add(a['config'])
  if row['runs_row']:
   n=int(row['runs_row']);assert n not in offsets and p.name==f'row-{n:04d}.json' and p.parent.parent.name=='listed';offsets.add(n)
   if inventory:
    r=inventory[n-1]
    assert not r['path'] and r['experiment']==a['cohort']
    assert all(a[k]==r[k] for k in ('task','model','config')) and r['valid']==str(a['official'])
    assert r['study']==('native_codex' if a['study'].startswith('codex-') else 'openai_sol' if a['study']=='custom-sol' else 'native_opencode')
  else:assert p.parent.parent.name==('extensions' if a['official'] else 'excluded')
 assert len(offsets)==299 and set(D.rglob('*.json'))==paths
 if inventory:assert offsets=={i for i,r in enumerate(inventory,1) if not r['path']}
 assert sum(v for (_,ok),v in counts.items() if ok)==422 and len(groups)==72
 for (co,*_),arms in groups.items():assert arms==({'transfer_sol','transfer_luna','transfer_minimal'} if co=='transfer' else {'full','bare','no_instructions','no_tools'})
 assert every['tool']==9780 and sum(every.values())==29502
 print('PASS: 436 trace digests and schemas, 422 official, 14 diagnostic, 299 inventory links, 36 quartets, 36 triplets, 29,502 events')
 if inventory:print('PASS: all 299 blank paths reconciled against the unmodified 848-row inventory')
if __name__=='__main__':verify(Path(sys.argv[1]) if len(sys.argv)>1 else None)
