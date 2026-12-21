"""Read-only audit of the completed cohort. No scheduler, provider or Docker calls."""
from pathlib import Path
import json, os, sys, csv, re, hashlib, math, tomllib
from collections import Counter
from datetime import datetime
from itertools import product
from statistics import mean

if not __debug__: raise RuntimeError('Do not disable assertions')
OUT=Path(__file__).resolve().parent
DATA=OUT/'data'
REPO=OUT.parents[1]
# Original manifests bind the pre-extension Python source. Point at a clean
# checkout of the first study for this private, read-only audit.
TB=Path(os.environ.get('SOL_LUNA_SOURCE',REPO/'tb_native')).resolve()
os.environ['LITELLM_LOCAL_MODEL_COST_MAP']='True'
sys.path.insert(0,str(TB))
import extension as e, run, audit, contrasts
from capture.matrix import check_capture, catalog_entries
if 'SOL_LUNA_ARCHIVE' in os.environ:
    e.OUT=Path(os.environ['SOL_LUNA_ARCHIVE']).resolve()
B=e.OUT/'science'
read=e.read
sha=e.sha
def load(file):
    with file.open() as stream: return list(csv.DictReader(stream))
def write(name, rows):
    with (DATA/(name+'.csv')).open('w',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
def only(items):
    x,=items
    return x
def records(f):
    return list(map(json.loads,f.read_text().splitlines()))
def same(x,y):
    return math.isclose(float(x),float(y),abs_tol=1e-10)
def duration(st):
    return (datetime.fromisoformat(st['finished_at'])-datetime.fromisoformat(st['started_at'])).total_seconds()
def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def verify():
    manifest=read(e.OUT/'manifest.json')
    q=manifest['queue']
    models=['gpt-6.2-sol','gpt-6-luna']
    efforts=['low','medium','high']
    tasks=['embedding-drift-monitor','session-window-debug','bun-sourcemap-leak',
           'wal-recovery-ordering','mvcc-lsm-compaction','cargo-flight-dispatch']
    assert q==['__'.join(['codex',m,h,a,t]) for i,t in enumerate(tasks)
               for m,h in product(models,efforts) for a in (['bare','full'] if i%2 else ['full','bare'])]
    assert len(set(q))==72 and set(q)=={p.name for p in (B/'jobs').iterdir() if p.is_dir()}
    assert {p.stem for p in (B/'checkpoints').glob('*.json')}==set(q)
    assert not list((B/'jobs_replaced').glob('*'))
    e.verify_sources(run,q,manifest)
    assert sha(e.OUT/'codex')==manifest['binary']
    folder=e.OUT/'audits'/e.AUDIT
    templates={m['slug']:m['model_messages']['instructions_template'] for m in catalog_entries(read(folder/'catalog.json'))}
    proof={}
    for f in (e.OUT/'validation').glob('*/accepted.json'):
        ptr=read(f)
        job=only((f.parent/ptr['attempt']/'jobs').iterdir())
        t=e.trial_dir(job)
        assert ptr['key']==manifest['key'] and e.evidence(t)==ptr['evidence']
        wire=t/'native-controller/requests.jsonl'
        assert ptr['capture']==sha(wire)
        ev=records(only((t/'native-controller/sessions').rglob('rollout-*.jsonl')))
        out=[x['payload']['output'] for x in ev if x['payload'].get('type')=='custom_tool_call_output']
        marker=only(re.findall(r'(?<![0-9a-f])[0-9a-f]{48}(?![0-9a-f])',str(out)))
        assert check_capture(wire,job.name,marker)==ptr['proof']==e.inspect_proof(job.name,t,'capture',audit.inspect_cell(str(job.parent),job.name))
        proof[f.parent.name]=ptr['proof']
    assert len(proof)==12
    log=(B/'logs/runner.log').read_text()
    starts=re.findall(r'\] start (codex__\S+) \(attempt 1\)',log)
    done=re.findall(r'\] done\s+(codex__[^:]+): ok ',log)
    assert starts==q and done==q[1:] and '71 cells to run, 1 already valid' in log
    attempts=[read(p) for p in sorted((B/'attempts').glob('*.json'))]
    health=[read(p) for p in sorted((B/'usage').glob('*.json'))]
    assert len(health)==72 and [a['cell'] for a in attempts]==q
    rows=load(B/'observations.csv')
    assert [r['cell'] for r in rows]==q
    obs=[]; checks=[]; calls=[]; match={}; roster={}; ids=set(); trials=set(); files=0
    rates=[]; checksums={}; evidence=[]; inventories={}; activity=[]
    for i,(name,r,a,u) in enumerate(zip(q,rows,attempts,health),1):
        _,model,effort,arm,task=name.split('__')
        cp=B/'checkpoints'/(name+'.json')
        c=read(cp); tr=e.trial_dir(B/'jobs'/name); base=tr/'native-controller'
        row=audit.inspect_cell(str(B/'jobs'),name)
        assert all(row.get(k)==v for k,v in a.items())
        assert all(('' if row.get(k) is None else str(row[k]))==v for k,v in r.items())
        capture=proof[e.label(name)]
        prompt=templates[model] if arm=='full' else e.presets.BARE_PROMPT.strip()
        expected=dict(capture,prompt_sha256=digest(prompt))
        assert c==dict(cell=name,key=manifest['key'],status='ok',evidence=e.evidence(tr),audit=e.AUDIT,proof=expected,capture=capture)
        assert expected==e.inspect_proof(name,tr,'science',row,expected)
        files+=len(c['evidence'])
        evidence.append(dict(order=i,cell=name,checkpoint_sha256=sha(cp),result_sha256=sha(tr/'result.json'),
                        rollout_sha256=sha(only((base/'sessions').rglob('rollout-*.jsonl'))),
                        ctrf_sha256=sha(tr/'verifier/ctrf.json'),execution_sha256=sha(base/'execution.json'),
                        containment_sha256=sha(base/'containment.json'),terminal_sha256=sha(base/'codex.txt'),
                        base_sha256=digest(prompt),log_done=int(name in done)))
        js=read(tr/'result.json')
        assert js['task_name']=='terminal-bench/'+task and js['trial_name']==r['trial']==tr.name and tr.name not in trials
        trials.add(tr.name)
        assert checksums.setdefault(task,js['task_checksum'])==js['task_checksum']
        sec=duration(js['agent_execution'])
        cap=tomllib.loads((run.TASKS_DIR/task/'task.toml').read_text())['agent']['timeout_sec']*js['config']['agent_timeout_multiplier']
        assert 0<sec<cap==3600 and round(sec/60,1)==row['wall_min']
        assert js['exception_info'] is None and js['reward_valid'] is True
        tests=read(tr/'verifier/ctrf.json')['results']
        status=Counter(x['status'] for x in tests['tests'])
        assert set(status)<={'passed','failed'}
        nt=len(tests['tests']); np=status['passed']
        testnames=sorted(x['name'] for x in tests['tests'])
        assert nt==len(testnames) and roster.setdefault(task,testnames)==testnames
        assert (nt,np,status['failed'])==tuple(tests['summary'][k] for k in ['tests','passed','failed'])
        assert (nt,np)==(row['tests_total'],row['tests_passed'])
        reward=float((tr/'verifier/reward.txt').read_text())
        if (tr/'verifier/reward.json').exists(): assert read(tr/'verifier/reward.json')['reward']==reward
        assert reward==row['reward']==row['solved']==int(np==nt) and same(np/nt,r['frac'])
        checks.extend(dict(order=i,cell=name,position=k,criterion=v['name'],passed=int(v['status']=='passed')) for k,v in enumerate(tests['tests'],1))
        ev=records(only((base/'sessions').rglob('rollout-*.jsonl')))
        def items(typ):return [x['payload'] for x in ev if x['type']==typ]
        meta=only(items('session_meta')); ctx=only(items('turn_context'))
        assert meta['cli_version']=='0.179.0' and meta['model_provider']=='openai'
        assert (ctx['model'],ctx['effort'])==(model,effort)
        assert row['terminal']=='turn.completed' and row['status']=='ok'
        records_u=items('token_usage_record')
        stats=Counter()
        for rec in records_u:
            assert rec['model']==model and rec['response_id'] not in ids
            ids.add(rec['response_id'])
            stats.update(rec['usage'])
        lines=(base/'codex.txt').read_text().splitlines()
        diagnostics=[l for l in lines if not l.startswith('{')]
        assert all('ERROR codex_core::tools::router:' in l for l in diagnostics)
        terminal=only(x for x in map(json.loads,(l for l in lines if l.startswith('{'))) if x['type']=='turn.completed')['usage']
        assert all(stats[k]==v for k,v in terminal.items())
        inp,cache,out,reason=[stats[k] for k in ['input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens']]
        assert (inp,cache,out,reason)==tuple(row[k] for k in ['in_tok','cache_tok','out_tok','reasoning_tok'])
        assert 0<=reason<=out and 0<=cache<=inp and stats['cache_write_input_tokens']==0 and stats['total_tokens']==inp+out
        ru=[x['rate_limits'] for x in items('event_msg') if x.get('rate_limits')]
        assert len(ru)==len(records_u)
        for v in ru:
            w=v['primary'];cr=v['credits']
            assert v['plan_type']=='prolite' and not v['rate_limit_reached_type'] and w['window_minutes']==10080
            assert cr['has_credits'] is False and float(cr['balance'])==0 and cr['unlimited'] is False
            rates.append((w['used_percent'],w['resets_at']))
        assert u['zero_credits'] and u['zero_resets'] and u['plan']=='prolite' and u['state']=='ready'
        assert all(w==u['windows'][0] for w in u['windows'])
        tools=[x for x in items('response_item') if x['type']=='custom_tool_call']
        returns=[x for x in items('response_item') if x['type']=='custom_tool_call_output']
        assert len(tools)==len(returns)==row['tool_calls']==len(records_u)-1
        assert [x['call_id'] for x in tools]==[x['call_id'] for x in returns]
        assert all(x['name']=='exec' for x in tools) and row['subagent_calls']==0
        for j,x in enumerate(tools,1):
            inp_text=x['input']
            calls.append(dict(order=i,cell=name,call=j,input_chars=len(inp_text),input_sha256=digest(inp_text),
              shell_refs=inp_text.count('tools.exec_command('),patch_refs=inp_text.count('tools.apply_patch('),
              stdin_refs=inp_text.count('tools.write_stdin(')))
        # Report exposed schemas separately from literal operations inside exec.
        schema=only(x for x in items('response_item') if x['type']=='additional_tools')['tools']
        schema_sha=digest(json.dumps(schema,sort_keys=True,separators=(',',':')))
        assert inventories.setdefault((model,arm),schema_sha)==schema_sha
        assert not [x for x in items('response_item') if x['type']=='function_call']
        completed=[x['item'] for x in items('event_msg') if x.get('type')=='item_completed']
        commands=[x for x in completed if x['type']=='CommandExecution']
        spans=[(x['started_at_ms'],x['completed_at_ms']) for x in items('event_msg') if x.get('item',{}).get('type')=='CommandExecution']
        scripts=[x['input'] for x in tools]
        batches=sum(bool(re.search(r'Promise\.all(?:Settled)?\s*\(\s*\[\s*tools\.',code))
                    and len(re.findall(r'\btools\.\w+\s*\(',code))>=2 for code in scripts)
        overlap=sum(max(t0,u0)<min(t1,u1) for j,(t0,t1) in enumerate(spans) for u0,u1 in spans[:j])
        activity.append(dict(order=i,cell=name,offered='|'.join(sorted(row['offered_tools'])),
            schema_sha256=schema_sha,exec_calls=len(scripts),commands=len(commands),
            failed_commands=sum(x.get('status')=='failed' for x in commands),
            file_changes=sum(x['type']=='FileChange' for x in completed),
            explicit_batches=batches,overlapping_command_pairs=overlap,repeated_inputs=len(scripts)-len(set(scripts))))
        o=dict(order=i,cell=name,model=model,effort=effort,preset=arm,task=task,task_checksum=js['task_checksum'],
          reward=int(reward),passed=np,tests=nt,frac=np/nt,tokens=inp+out,in_tok=inp,cache_tok=cache,uncached=inp-cache,
          out_tok=out,reasoning_tok=reason,other_output=out-reason,seconds=sec,trial_seconds=duration(js),tool_calls=len(tools),
          responses=len(records_u),first_input=records_u[0]['usage']['input_tokens'],last_input=records_u[-1]['usage']['input_tokens'],
          router_errors=len(diagnostics))
        obs.append(o)
        match.setdefault((model,effort,task),{})[arm]=dict(o,wall_min=row['wall_min'],subagent_calls=0)
    assert len(match)==36 and all(set(x)=={'full','bare'} for x in match.values())
    paired=load(B/'paired.csv')
    diffs={}
    for r in paired:
        key=(r['model'],r['effort'],r['task']); v=match[key]; m=r['metric']
        f,b=v['full'][m],v['bare'][m]
        assert all(same(x,r[k]) for x,k in [(f,'full'),(b,'bare'),(f-b,'full_minus_bare')])
        assert (r['mode'],*key,m) not in diffs
        diffs[r['mode'],*key,m]=f-b
    assert len(diffs)==2*36*len(contrasts.METRICS)
    effects=load(B/'effects.csv')
    for r in effects:
        mode,m,h,k=r['mode'],r['model'],r['effort'],r['metric']
        def delta(model,effort):return mean(diffs[mode,model,effort,t,k] for t in tasks)
        if m=='Sol minus Luna': diff=delta(models[0],h)-delta(models[1],h)
        elif ' minus ' in h:
            hi,lo=h.split(' minus ');diff=delta(m,hi)-delta(m,lo)
        else:
            diff=delta(m,h)
            for arm in ('full','bare'): assert same(mean(match[m,h,t][arm][k] for t in tasks),r[arm])
        assert int(r['n'])==6 and same(diff,r['difference'])
    assert len(effects)==300
    summary=dict(cells=len(q),starts=len(starts),done=len(done),recovered=q[0],pairs=len(match),attempts=len(attempts),
      verifier_outcomes=len(checks),files_verified=files,stored_pair_rows=len(diffs),stored_effect_rows=len(effects),
      task_revision=run.TB_REVISION,original_key=manifest['key'],audit_key=e.source_key(run,q),
      manifest_sha256=sha(e.OUT/'manifest.json'),log_sha256=sha(B/'logs/runner.log'),
      tools=len(calls),unique_usage_records=len(ids),mock_receipts=len(proof),executor_sha256=manifest['binary'],controller_image=manifest['image'])
    assert len(rates)==len(ids) and len(health)==len(obs)
    for file,rows in [('rollouts',obs),('checks',checks),('tools',activity),('calls',calls),('evidence',evidence)]:
        write(file,rows)
    (DATA/'integrity.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(summary)
if __name__=='__main__': verify()
