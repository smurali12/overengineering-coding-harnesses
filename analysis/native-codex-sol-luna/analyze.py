"""Paired reanalysis of verified public-safe columns. All resampling is by whole task."""
from pathlib import Path
from itertools import product
import json
import pandas as pd
import numpy as np
if not __debug__: raise RuntimeError('Do not disable assertions')
root=Path(__file__).resolve().parent
data=root/'data'
d=pd.read_csv(data/'rollouts.csv')
tasks=list(d.task.unique())
M=['gpt-6.2-sol','gpt-6-luna']
H=['low','medium','high']
K=['model','effort','task']
metrics=['reward','frac','tokens','in_tok','cache_tok','uncached','out_tok','reasoning_tok','other_output','seconds','trial_seconds','tool_calls','responses','first_input','last_input','router_errors']
def save(df,f):
    pd.DataFrame(df).to_csv(data/(f+'.csv'),index=False)
assert d.cell.nunique()==len(d)==72 and len(tasks)==6
assert (d.tokens==d.in_tok+d.out_tok).all() and np.allclose(d.frac,d.passed/d.tests)
for w in [0,.1,.25,.5,1]:
    name='proxy_'+str(w)
    d[name]=d.uncached+w*d.cache_tok+d.out_tok
    metrics.append(name)
F,B=[d[d.preset==a].set_index(K).sort_index() for a in ['full','bare']]
assert F.index.equals(B.index) and len(F)==36 and F.index.is_unique and (F.tests==B.tests).all()
P=pd.concat([F[['order','passed','tests']+metrics].add_prefix('full_'),
             B[['order','passed','tests']+metrics].add_prefix('bare_'),
             (F[metrics]-B[metrics]).add_prefix('delta_')],axis=1).reset_index()
P['bare_saving']=P.delta_tokens/P.full_tokens
save(P,'pairs')
# All 6**6 ordered task resamples, with replacement. Same task draw for all arms.
idx=np.array(list(product(range(6),repeat=6)))
W=np.eye(6)[idx].mean(axis=1)
leave=(1-np.eye(6))/5
def bounds(x):
    return np.quantile(x,[.025,.975],axis=0,method='inverted_cdf')
def blocks(m,h):
    return P[((P.model==m) if m!='both' else True) & ((P.effort==h) if h!='all' else True)] if (m,h)!=('both','all') else P
def matrix(p,arm):
    return p.groupby('task')[[arm+'_'+k for k in metrics]].mean().loc[tasks].to_numpy()
def estimates(m,h,X,Y,n,kind='arm'):
    D=X-Y
    low,high=bounds(W@D)
    lo=leave@D
    for j,k in enumerate(metrics):
        r=dict(comparison=kind,model=m,effort=h,metric=k,n_pairs=n,task_clusters=6,first=X[:,j].mean(),second=Y[:,j].mean(),
               delta=D[:,j].mean(),lo=low[j],hi=high[j],omit_min=lo[:,j].min(),omit_max=lo[:,j].max())
        if kind=='arm' and k not in ['reward','frac'] and X[:,j].min()>0:
            a,b=bounds((W@D[:,j])/(W@X[:,j]))
            r.update(saving=D[:,j].sum()/X[:,j].sum(),saving_lo=a,saving_hi=b)
        effects.append(r)
        for task,delta in zip(tasks,lo[:,j]):
            jack.append(dict(comparison=kind,model=m,effort=h,metric=k,removed=task,delta=delta))
def tab(p,m,h,t):
    z=dict(model=m,effort=h,task=t,n=len(p))
    for k in metrics:
        for a in ['full','bare']: z[a+'_'+k]=p[a+'_'+k].mean()
        z['delta_'+k]=p['delta_'+k].mean()
        if k in ['tokens','in_tok','cache_tok','uncached','out_tok','reasoning_tok','seconds','tool_calls','proxy_0']:
            z['saving_'+k]=p['delta_'+k].sum()/p['full_'+k].sum() if p['full_'+k].sum() else None
        if k in ['tokens','reward','frac','seconds','tool_calls','out_tok','proxy_0']:
            for lab,s in [('positive',1),('negative',-1),('tie',0)]:
                z[k+'_'+lab]=sum(np.sign(p['delta_'+k])==s)
    z['both_solved']=sum((p.full_reward==1)&(p.bare_reward==1))
    z['neither_solved']=sum((p.full_reward==0)&(p.bare_reward==0))
    return z
effects=[];jack=[]; summaries=[];D={}
for m,h in product(['both']+M,['all']+H):
    p=blocks(m,h); X,Y=matrix(p,'full'),matrix(p,'bare')
    D[m,h]=X-Y
    summaries.append(tab(p,m,h,'all'))
    estimates(m,h,X,Y,len(p))
    if h=='all':
        for t in tasks:summaries.append(tab(p[p.task==t],m,h,t))
for m in ['both']+M:
    for hi,lo in [('high','low'),('high','medium'),('medium','low')]:
        estimates(m,hi+' minus '+lo,D[m,hi],D[m,lo],24 if m=='both' else 12,'effort')
for h in ['all']+H:
    estimates('Sol minus Luna',h,D[M[0],h],D[M[1],h],36 if h=='all' else 12,'model')
estimates('Sol minus Luna','high minus low',D[M[0],'high']-D[M[0],'low'],D[M[1],'high']-D[M[1],'low'],24,'three_way')
save(summaries,'summary');save(effects,'effects');save(jack,'leave_one_out')
save(d.groupby(['model','effort','preset'])[metrics].sum().reset_index(),'totals')
identical=P[P.delta_frac==0]
sens=[]
for lab,p in [('all',P),('tied_fraction',identical),('tied_reward',P[P.delta_reward==0]),
              ('omit_largest_token_gap',P.drop(P.delta_tokens.abs().idxmax())),('omit_first_pair',P[P.full_order!=1]),
              ('full_first',P[P.full_order<P.bare_order]),('bare_first',P[P.full_order>P.bare_order])]:
    sens.append(dict(subset=lab,**tab(p,'both','all','varies')))
save(sens,'sensitivity')
def comparison():
    repo=root.parents[1]
    hist=repo/'tb_opencode/research'
    old=hist/'native-opencode-persistence-v1/data'
    phase=hist/'native-opencode-phase2-results/data'
    v1=pd.read_csv(old/'rollouts.csv')
    v2=pd.read_csv(phase/'rollouts.csv')
    bl=pd.read_csv(old/'baseline-rollouts.csv')
    sol=M[0]
    results=[]
    def add(label,level,x,y):
        assert x.index.equals(y.index) and x.index.is_unique and (x.tests==y.tests).all() if 'tests' in x else x.index.equals(y.index) and x.index.is_unique
        r=dict(comparison=label,effort=level,n=len(x),tasks='|'.join(sorted(set(x.index.get_level_values('task')))))
        for arm,t in [('on',x),('off',y)]:
            for k in ['reward','fraction','tokens','cached','output']:
                r[arm+'_'+k]=t[k].mean()
        r.update(saving=1-y.tokens.sum()/x.tokens.sum(),
                 ex_cache_saving=1-(y.tokens-y.cached).sum()/(x.tokens-x.cached).sum())
        results.append(r)
    cod=d[d.model==sol].rename(columns=dict(frac='fraction',cache_tok='cached',out_tok='output'))
    v1=v1.rename(columns=dict(observed_tokens='tokens'))
    v1['output']=v1.visible+v1.reasoning
    v2=v2[(v2.cohort=='primary')&(v2.model==sol)]
    for df,key,arms,label,fields in [(cod,'preset',['full','bare'],'Codex',['task','effort']),
                                     (v2,'condition',['native','ALL'],'OpenCode Phase 2',['task','effort']),
                                     (v1[v1.model==sol],'arm',['present','absent'],'OpenCode persistence',['task','repetition'])]:
        x,y=[df[df[key]==a].set_index(fields).sort_index() for a in arms]
        add(label,'all' if 'effort' in fields else 'high',x,y)
        if 'effort' in fields:
            for h in H:add(label,h,x.xs(h,level='effort'),y.xs(h,level='effort'))
            for overlap in [['mvcc-lsm-compaction']] + ([sorted(v1.task.unique())] if label=='Codex' else []):
                a,b=[z[z.index.get_level_values('task').isin(overlap)] for z in [x,y]]
                if len(overlap)>1:a,b=[z.xs('high',level='effort') for z in (a,b)]
                add(label+' shared','all' if len(overlap)==1 else 'high',a,b)
    save(results,'opencode')
    baseline=bl[bl.model==sol].merge(cod[(cod.effort=='high') & (cod.preset=='full')],on=['task','task_checksum'])
    assert len(baseline)==2
    save(baseline[['task','task_checksum','reward_x','fraction_x','observed_tokens','reward_y','fraction_y','tokens']].rename(
        columns={'reward_x':'OpenCode_solve','fraction_x':'OpenCode_fraction','observed_tokens':'OpenCode_tokens','reward_y':'Codex_solve','fraction_y':'Codex_fraction','tokens':'Codex_tokens'}),'shared_baseline')
comparison()
print('Verified matches',len(P),'Clusters',len(tasks),'ordered resamples',len(idx))
# Symmetric product identity for input totals. Parts are descriptive, not mediated effects.
T=P[K+['full_order','bare_order','delta_in_tok','delta_out_tok','delta_tokens']].copy()
mean_calls=(P.full_responses+P.bare_responses)/2
avg_f=P.full_in_tok/P.full_responses
avg_b=P.bare_in_tok/P.bare_responses
T['response_count']=(avg_f+avg_b)/2*P.delta_responses
T['first_input_offset']=mean_calls*P.delta_first_input
T['growth']=mean_calls*(avg_f-avg_b-P.delta_first_input)
assert np.allclose(T.response_count+T.first_input_offset+T.growth,T.delta_in_tok)
save(T,'input_decomposition')
print(T[['response_count','first_input_offset','growth','delta_out_tok']].sum())
