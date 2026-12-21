"""Run offline with python3 -B analysis/trial-traces/validate.py [original-RUNS.csv]."""
from pathlib import Path
import csv, json, hashlib, sys, subprocess
from collections import Counter
assert __debug__
D=Path(__file__).resolve().parent
R=D.parents[1]
def rows(p):
 with p.open(newline='') as f:return list(csv.DictReader(f))
def read(p):return json.loads(p.read_bytes())
def lines(p):return [json.loads(s) for s in p.read_bytes().splitlines()]
def check():
 checksum=D/'SHA256SUMS'
 if checksum.exists():
  for entry in checksum.read_text().splitlines():
   sha,rel=entry.split('  ',1);p=R/rel
   assert not p.is_symlink() and p.resolve().is_relative_to(R) and hashlib.sha256(p.read_bytes()).hexdigest()==sha,rel
 subprocess.run([sys.executable,'-B',str(D.parent/'agent-traces/validate.py'),*sys.argv[1:]],check=True)
 rich=rows(D/'manifest.csv');supp=rows(D.parent/'agent-traces/manifest.csv')
 assert len(rich)==len(supp)==len({x['path'] for x in rich})==436
 total=Counter();ids=set()
 for n,(r,m) in enumerate(zip(rich,supp),1):
  d=R/r['path'];assert d.resolve().is_relative_to(R) and r['supplement']==m['path']
  assert all(r[k]==v for k,v in m.items() if k not in ('path','events','sha256'))
  a=read(R/m['path']);t=a['assignment'];c=read(d/'config.json');h=read(d/'result.json')
  assert c==h['config'] and c['trial_name']==h['trial_name']==f'trial-{n:04d}'
  assert c['agent']['kwargs']['preset']==t['config'] and c['agent']['kwargs']['reasoning_effort']==t['effort']
  assert c['task']['name']==t['task'] and c['agent']['model_name']==t['model']
  assert h['reward_valid']==t['official'] and h['verifier_result']['rewards']['reward']==t['reward']
  assert h['outcome']=={k:t[k] for k in h['outcome']}
  v=d/'verifier'
  assert [q['status'] for q in read(v/'ctrf.json')['results']['tests']]==a['checks_by_ordinal']
  assert (v/'test-stdout.txt').is_file()
  assert (v/'reward.txt').exists()==t['official']
  if t['official']:assert float((v/'reward.txt').read_text())==read(v/'reward.json')['reward']==t['reward']
  else:assert read(v/'diagnostic.json')['official']==False and t['reward'] is None
  if t['verifier_stage']=='gates':assert t['reward']==0 and t['fraction'] is None
  files=read(d/'artifacts/manifest.json');assert len(files)==int(r['workspace_files'])
  for f in files:
   p=d/f['destination'];assert p.is_file() and not p.is_symlink() and p.resolve().is_relative_to((d/'artifacts/app').resolve())
   assert f['destination']=='artifacts'+f['source']
  assert sum(read(d/'redactions.json').values())==int(r['redactions'])
  u=lines(d/'agent/usage.jsonl');tr=read(d/'agent/trajectory.json')
  ref=[e for e in a['events'] if e['event'] in ('call_usage','usage')]
  assert len(ref)==len(u)==int(r['receipts'])
  for e,z in zip(ref,u):
   assert z['type']==e['event'] and z['usage']=={k:e[k] for k in ('input_tokens','cached_input','output_tokens','reasoning_tokens')}
  if t['study']=='custom-sol':
   assert len(tr['traj'])==int(r['responses'])
   assert [z['exit_code'] for z in tr['traj'] if 'cmd' in z]==[e['exit_code'] for e in a['events'] if e['event']=='tool']
   assert all('obs' in z for z in tr['traj'] if 'cmd' in z)
  else:
   assert tr['session_id']==c['trial_name'] and tr['session_id'] not in ids
   ids.add(tr['session_id'])
   steps=tr['steps'];timeline=lines(d/'agent/events.jsonl');seen=set();done=set();responses=set()
   assert [v['receipt'] for v in timeline if v['type']=='usage']==list(range(1,len(u)+1))
   assert len([v for v in timeline if v['type']=='command'])==int(r['commands'])
   assert len([v for v in timeline if v['type']=='edit'])==int(r['edits'])
   for v in timeline:
    if 'step' not in v:continue
    s=steps[v['step']-1];assert s['step_id']==v['step'] and s['source']=='agent'
    if v['type']=='response':
     assert s['extra']['phase'] in ('commentary','final_answer') and 'tool_calls' not in s
     responses.add(v['step']);continue
    key=v['call'];assert s['tool_calls'][0]['tool_call_id']==key
    if v['type']=='tool_call':
     assert key not in seen;seen.add(key)
    else:
     assert key in seen and key not in done and s['observation']['results'][0]['source_call_id']==key
     done.add(key)
   assert len(done)==int(r['returns'])==t['tool_calls'] and len(seen-done)==int(r['unfinished'])
   assert len(responses)==int(r['responses']) and len(responses)+len(seen)==len(steps)
   assert sum(s['extra'].get('status')=='unfinished' for s in steps)==len(seen-done)
  total.update({k:int(r[k] or 0) for k in ('responses','returns','unfinished','receipts','checks','workspace_files','tokens')})
 assert total==Counter(responses=2168,returns=9780,unfinished=2,receipts=8982,checks=10970,workspace_files=1528,tokens=382536449)
 print('PASS trial links, calls, outcomes, workspace manifests and usage',dict(total))
if __name__=='__main__':check()
