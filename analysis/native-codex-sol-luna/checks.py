"""Checks on the derived results and quantitative report tables."""
import json,re
from pathlib import Path
import numpy as np
import pandas as pd
if not __debug__:raise RuntimeError('Do not disable assertions')
root=Path(__file__).resolve().parent
def read(n):return pd.read_csv(root/'data'/(n+'.csv'))
r,p,s,e,t,u,a=map(read,['rollouts','pairs','summary','effects','checks','tools','calls'])
info=json.loads((root/'data/integrity.json').read_text())
assert info['cells']==72 and info['done']==71 and info['files_verified']==432
assert len(p)==36 and p[['task','effort','model']].drop_duplicates().shape[0]==36
assert len(t)==2508 and t.groupby('order').passed.sum().tolist()==r.passed.tolist()
assert len(a)==759 and a.groupby('order').size().tolist()==r.tool_calls.tolist()
manifest=read("evidence")
assert manifest.cell.equals(r.cell) and manifest.log_done.sum()==71
assert r.loc[manifest.log_done==0,'cell'].tolist()==[info['recovered']]
assert r.responses.sum()==info['unique_usage_records']==831 and info['mock_receipts']==12
assert r.order.tolist()==list(range(1,73))
assert r.equals(r.drop_duplicates(['task','model','preset','effort']))
assert r.groupby('task').task_checksum.nunique().eq(1).all()
assert len(r.groupby(['model','effort','preset']))==12
assert r.groupby(['model','effort','preset']).task.nunique().eq(6).all()
assert (r.reward==(r.passed==r.tests)).all() and np.allclose(r.frac,r.passed/r.tests)
assert t.groupby('order').size().tolist()==r.tests.tolist()
assert t.passed.isin([0,1]).all() and not t.duplicated(['order','position']).any()
assert (r.in_tok==r.cache_tok+r.uncached).all()
assert (r[['in_tok','out_tok','cache_tok','uncached','reasoning_tok','other_output']]>=0).all().all()
for source in (t,a,u):
    assert source.cell.equals(source.order.map(r.set_index('order').cell))
assert u.order.equals(r.order) and u.exec_calls.equals(r.tool_calls)
assert u.commands.sum()==605 and u.failed_commands.sum()==92 and u.file_changes.sum()==170
assert u.explicit_batches.sum()==16 and sum(u.explicit_batches>0)==6
assert u.overlapping_command_pairs.sum()==12
active=(u.explicit_batches+u.overlapping_command_pairs)>0
assert r.loc[active,'model'].eq('gpt-6.2-sol').all() and r.loc[active,'preset'].eq('full').all()
assert u.explicit_batches.groupby(r.effort).sum().to_dict()==dict(low=0,medium=4,high=12)
for row,tools in zip(r.itertuples(),u.itertuples(),strict=True):
    names={'clock.sleep','functions.exec','functions.wait','functions.request_user_input_async'}
    if row.model=='gpt-6.2-sol':
        names.add('functions.send_message_to_user_async')
    if row.preset=='full':
        names.add('functions.list_agent_models')
        names.update('collaboration.'+x for x in ['spawn_agent','followup_task','interrupt_agent',
                                                  'list_agents','send_message','wait_agent'])
    assert tools.offered=='|'.join(sorted(names))
for arm in ('full','bare'):
    matched=r.set_index('order').loc[p[arm+'_order']].reset_index()
    assert matched.preset.eq(arm).all()
    for k in ('task','model','effort'):
        assert matched[k].equals(p[k])
    for k in ('frac','reward','tokens','passed','tests','in_tok','out_tok','reasoning_tok','cache_tok','seconds','tool_calls'):
        assert np.allclose(matched[k],p[arm+'_'+k])
for c in p.filter(regex='^delta_'):
    k=c[6:]
    assert np.allclose(p[c],p['full_'+k]-p['bare_'+k])
assert r.tokens.sum()==14573370 and r.cache_tok.sum()==12980331
assert all((r.seconds>0)&(r.seconds<3600)) and r.cell.nunique()==72
assert np.allclose(r.tokens,r.in_tok+r.out_tok)
assert np.allclose(r.other_output+r.reasoning_tok,r.out_tok)
assert (p.full_reward.sum(),p.bare_reward.sum())==(10,10)
assert (sum(p.delta_reward>0),sum(p.delta_reward<0),sum(p.delta_reward==0))==(1,1,34)
assert (sum(p.delta_frac>0),sum(p.delta_frac<0),sum(p.delta_frac==0))==(6,3,27)
assert (p.delta_tokens>0).sum()==33 and (p.delta_seconds>0).sum()==30
assert sum((p.delta_frac<=0)&(p.delta_tokens>0))==27
assert (p.delta_proxy_0>0).sum()==23
assert p.delta_tokens.sum()==4712100 and p.delta_cache_tok.sum()==4630971
assert p.delta_tokens.abs().max()==860235 and np.isclose(p.delta_frac.max(),15/37)
assert set(p.loc[p.delta_reward!=0,'full_order'])=={5,38}
assert set(p.loc[p.model=='gpt-6.2-sol','delta_first_input'])=={8799}
assert set(p.loc[p.model=='gpt-6-luna','delta_first_input'])=={6901}
text=(root/'README.md').read_text()
tables=[[line.strip('|').split('|') for line in block.splitlines()[2:]] for block in text.split('\n\n') if block.startswith('|')]
def values(v):return [float(a.replace(',','').replace('−','-')) for a in re.findall(r'[+−]?[\d,]*\d(?:\.\d+)?',v)]
def check(row,vals,err=.00501):
    actual=values('|'.join(row[1:]))
    assert len(actual)==len(vals) and np.allclose(actual,vals,rtol=0,atol=err),(row,vals,actual)
arm=s[s.task=='all']
for row,x in zip(tables[0],arm[arm.effort=='all'].itertuples(),strict=True):
    ci=e.query("model==@x.model and metric=='frac' and effort=='all'").iloc[0]
    check(row,[x.n,x.full_reward*x.n,x.bare_reward*x.n,100*x.full_frac,100*x.bare_frac,100*x.delta_frac,100*ci.lo,100*ci.hi,x.frac_positive,x.frac_negative,x.frac_tie])
for rows,x in zip(zip(tables[1],tables[4],strict=True),arm[(arm.model!='both')&(arm.effort!='all')].itertuples(),strict=True):
    check(rows[0],[6*x.full_reward,6*x.bare_reward,x.full_frac*100,x.bare_frac*100,x.delta_frac*100,round(x.full_tokens),round(x.bare_tokens),x.saving_tokens*100])
    check(rows[1],[round(y) for y in [x.full_in_tok,x.bare_in_tok,x.full_out_tok,x.bare_out_tok,x.full_reasoning_tok,x.bare_reasoning_tok]]+[x.full_seconds,x.bare_seconds,x.full_tool_calls,x.bare_tool_calls],.051)
for row,x in zip(tables[2],s.query("model=='both' and task!='all'").itertuples(),strict=True):
    check(row,[r[r.task==x.task].tests.iloc[0],x.full_reward*6,x.bare_reward*6,x.full_frac*100,x.bare_frac*100,round(x.full_tokens),round(x.bare_tokens),x.saving_tokens*100])
for row,k in zip(tables[3],['tokens','in_tok','cache_tok','uncached','out_tok','reasoning_tok','other_output','seconds','tool_calls','responses'],strict=True):
    ci=e.query("model=='both' and effort=='all' and metric==@k").iloc[0]
    check(row,[round(r[r.preset==h][k].sum(),1) for h in ['full','bare']]+[ci.saving*100,ci.saving_lo*100,ci.saving_hi*100])
for row,x in zip(tables[5],read('opencode').iloc[[0,11,6]].itertuples(),strict=True):
    check(row,[x.n,x.n*x.on_reward,x.n*x.off_reward,x.saving*100,x.ex_cache_saving*100])
assert len(tables)==6
html=(root/'report.html').read_text()
assets=re.findall(r'!\[.*?\]\((figures/[^)]+)\)',text)
assert len(set(assets))==len(assets)==6 and re.findall(r'src="(figures/[^"]+)"',html)==assets
assert set(root.glob('figures/*'))=={(root/path).with_suffix(ext) for path in assets for ext in ('.png','.pdf')}
assert all((root/url).is_file() for url in re.findall(r'(?:src|href)="(.*?)"',html))
for k,v in [('frac',(.0058,-.0306,.0384)),('reward',(0,-.08333,.08333))]:
    row=e.query("comparison=='arm' and model=='both' and effort=='all' and metric==@k").iloc[0]
    assert np.allclose([row.delta,row.lo,row.hi],v,atol=.00005)
assert np.isclose(1-p.bare_proxy_0.sum()/p.full_proxy_0.sum(),.0969,atol=.00005)
print('Verified 72 observations, 36 pairs, six report tables, six figures and the tool audit.')
