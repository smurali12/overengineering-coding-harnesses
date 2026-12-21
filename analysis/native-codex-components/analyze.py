"""Matched four-way analysis. Public inputs are exported by audit_records.py."""
from pathlib import Path
from itertools import product
from functools import lru_cache
import json
import pandas as pd
import numpy as np
if not __debug__:raise RuntimeError('Keep assertions enabled')
D=Path(__file__).resolve().parent/'data'
M=['gpt-6.2-sol','gpt-6-luna']
H=['low','medium','high']
K=['model','effort','task']
spec=json.loads((D/'weights.json').read_text())
A=spec['order']
assert A==['full','no_instructions','no_tools','bare']
W={**dict(zip(A,np.eye(4))),**spec['weights']}
MET=['reward','frac','tokens','in_tok','cache_tok','uncached','out_tok','reasoning_tok','seconds','tool_calls','responses',
     'first_input','trial_seconds','command_events','file_changes','failed_commands','batch_calls','overlapping_command_pairs',
     'repeated_exec_inputs','other_output','proxy0','proxy10','proxy25','proxy50']
def save(rows,name):pd.DataFrame(rows).to_csv(D/(name+'.csv'),index=False,float_format='%.12g')

@lru_cache(None)
def boot(n):
    # Compress equiprobable ordered draws to counts, retaining their multiplicities.
    z=np.array(list(product(range(n),repeat=n)))
    x=np.stack([(z==i).sum(1) for i in range(n)],1)
    return np.unique(x,axis=0,return_counts=True)

def bounds(draws,counts):
    i=draws.argsort()
    j=np.searchsorted(counts[i].cumsum(),np.ceil(np.array([.025,.975])*counts.sum()))
    return draws[i[j]]

def get():
    d=pd.read_csv(D/'cells.csv')
    tasks=list(d.task.unique())
    assert len(tasks)==6 and set(d.status)=={'ok'}
    assert len(d)==d.cell.nunique()==144 and set(map(tuple,d[K+['preset']].values))==set(product(M,H,tasks,A))
    assert d.loc[d.frac.isna(),'cell'].tolist()==['codex__gpt-6-luna__low__no_tools__wal-recovery-ordering']
    assert (d.frac.isna()==(d.stage=='gates')).all() and (d.tests_total.eq(d.expected_tests)==d.frac.notna()).all()
    represented=d.frac.notna()
    assert np.allclose(d.frac[represented],(d.tests_passed/d.expected_tests)[represented])
    d['other_output']=d.out_tok-d.reasoning_tok
    for w in [0,10,25,50]:d['proxy'+str(w)]=d.uncached+w/100*d.cache_tok+d.out_tok
    assert not d[[x for x in MET if x!='frac']].isna().any().any()
    return d,tasks

def summary(d):
    rows=[]
    for name in ([],['model'],['effort'],['task'],['model','effort'],['model','task']):
        for key,z in d.groupby(name+['preset'],sort=False):
            n=len(z); miss=z.frac.isna().sum(); s=z.frac.sum()
            r=dict(model='all',effort='all',task='all')
            r.update(zip(name+['preset'],key))
            r.update(n=n,solves=z.reward.sum(),solve_rate=z.reward.mean(),measured_frac=n-miss,
                     frac_observed=z.frac.mean(),frac_min=s/n,frac_max=(s+miss)/n)
            for k in MET[2:]:r[k]=z[k].sum();r['mean_'+k]=z[k].mean()
            rows.append(r)
    save(rows,'summary')

def analyze():
    d,tasks=get()
    summary(d)
    keys=list(product(M,H,tasks))
    raw=d.set_index(K+['preset']).loc[[(*k,a) for k in keys for a in A],MET].to_numpy().reshape(2,3,6,4,-1)
    mat=np.array(list(W.values()))
    # Each occurrence of the one unobserved score shares a common endpoint.
    results=[]
    for x in (0.,1.):
        results.append(np.einsum('mhtak,ca->mhtck',np.nan_to_num(raw,nan=x),mat))
    low,high=results
    for z in results:
        assert np.allclose(z[:,:,:,8]+z[:,:,:,9],z[:,:,:,11])
    blocks=[];effects=[];omitted=[];ratios=[];decomp=[]
    for m,h,t in product(range(2),range(3),range(6)):
        for j,k in enumerate(MET):
            v=low[m,h,t,:,j];u=high[m,h,t,:,j]
            blocks.append(dict(model=M[m],effort=H[h],task=tasks[t],metric=k,**{
                c:(v[i] if u[i]==v[i] else None) for i,c in enumerate(W)}))
        for i,j in [(0,1),(2,3),(0,2),(1,3),(0,3)]:
            x,y=raw[m,h,t,[i,j],:]
            def parts(z):
                n=z[MET.index('responses')];p=z[MET.index('first_input')]
                return n,p,z[MET.index('in_tok')]/n
            n,p,a=parts(x);v,q,b=parts(y)
            r=dict(model=M[m],effort=H[h],task=tasks[t],first=A[i],second=A[j],
                   count=(a+b)*(n-v)/2,initial=(n+v)*(p-q)/2,growth=(n+v)*(a-b-p+q)/2,
                   output=x[6]-y[6],tokens=x[2]-y[2])
            assert np.isclose(r['tokens'],sum(r[k] for k in ('count','initial','growth','output')))
            decomp.append(r)
    save(blocks,'blocks');save(decomp,'decomposition')
    detail=[]
    for t,task in enumerate(tasks):
        x,y=[v[:,:,t].mean(axis=(0,1)) for v in (low,high)]
        for i,c in enumerate(W):
            for j,k in enumerate(MET):
                l,u=sorted((x[i,j],y[i,j]))
                detail.append(dict(task=task,blocks=6,contrast=c,metric=k,lower=l,upper=u))
    save(detail,'task_effects')
    def summarize(label,m,h,L,U,ts,scope='primary'):
        # Shape task x repeated settings x contrast x metric. Ragged 35-block
        # sensitivity handled by a per-task denominator. All main grids are balanced.
        n=len(ts);freq,mult=boot(n)
        den=np.isfinite(L[:,:,0,0]).sum(1);N=den.sum()
        def sums(Z):return np.nansum(Z,axis=1).reshape(n,-1)
        x,y=sums(L),sums(U)
        xs,ys=x.sum(0),y.sum(0)
        B=(freq@den)[:,None]
        xboot,yboot=freq@x/B,freq@y/B
        if label=='level' and scope=='primary':
            for a in range(1,4):
                for var in ['tokens','uncached','cache_tok','out_tok','reasoning_tok','seconds','tool_calls','proxy0','proxy10','proxy25','proxy50']:
                    j=MET.index(var); v=x[:,j];b=x[:,a*len(MET)+j]
                    if v.min()<=0:continue
                    l,r=bounds(1-(freq@b)/(freq@v),mult)
                    ratios.append(dict(model=m,effort=h,preset=A[a],metric=var,saving=1-b.sum()/v.sum(),lo=l,hi=r))
        for i,c in enumerate(W):
            for j,k in enumerate(MET):
                if scope!='primary' and k!='frac':continue
                col=i*len(MET)+j
                v=L[:,:,i,j];b=U[:,:,i,j];valid=(v==b)&np.isfinite(v)
                exact=valid.sum()==N
                l,b1=bounds(xboot[:,col],mult)
                a1,r=bounds(yboot[:,col],mult) if not exact else (l,b1)
                lo,hi=sorted([xs[col]/N,ys[col]/N])
                rec=dict(scope=scope,comparison=label,model=m,effort=h,contrast=c,metric=k,blocks=N,tasks=n,
                     estimate=lo if exact else None,lower=lo,upper=hi,boot_lo=min(l,a1),boot_hi=max(b1,r),
                     positive=((v>1e-10)&valid).sum(),negative=((v< -1e-10)&valid).sum(),
                     tie=((np.abs(v)<1e-10)&valid).sum(),unknown=N-valid.sum())
                effects.append(rec)
                if label=='level' and scope=='primary' and h=='all':
                    for ix,t in enumerate(ts):
                        z=sorted([(xs[col]-x[ix,col])/(N-den[ix]),(ys[col]-y[ix,col])/(N-den[ix])])
                        omitted.append(dict(model=m,contrast=c,metric=k,omitted=t,lower=z[0],upper=z[1]))
    for m in M+['all']:
        for h in H+['all']:
            def select(z):
                z=z[[M.index(m)] if m!='all' else [0,1]]
                z=z[:,[H.index(h)] if h!='all' else [0,1,2]]
                return z.transpose(2,0,1,3,4).reshape(6,-1,len(W),len(MET))
            L,U=select(low),select(high)
            summarize('level',m,h,L,U,tasks)
            idx=np.any(L!=U,axis=(2,3))
            if idx.any():
                ll=L.copy();ll[idx]=np.nan;use=~np.all(idx,axis=1)
                summarize('level',m,h,ll[use],ll[use],np.array(tasks)[use],'common_blocks')
                keep=~np.any(idx,axis=1)
                summarize('level',m,h,L[keep],U[keep],np.array(tasks)[keep],'common_tasks')
            if m=='all':
                def modelgap(z):return np.split(z,2,axis=1)[0]-np.split(z,2,axis=1)[1]
                summarize('model','Sol minus Luna',h,modelgap(L),modelgap(U),tasks)
            if h=='all':
                for hi,lo in [(2,0),(1,0),(2,1)]:
                    def gap(z):return z[:,hi::3]-z[:,lo::3]
                    summarize('effort',m,H[hi]+' minus '+H[lo],gap(L),gap(U),tasks)
                    if m=='all':summarize('three_way','Sol minus Luna',H[hi]+' minus '+H[lo],modelgap(gap(L)),modelgap(gap(U)),tasks)
    save(effects,'effects'); save(omitted,'omit_task');save(ratios,'savings')
    print('Verified 36 blocks. Recorded endpoint bounds, paired contrasts and exact task bootstrap.')
if __name__=='__main__':analyze()
