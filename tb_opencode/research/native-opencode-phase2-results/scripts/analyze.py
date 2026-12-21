"""Offline contrasts from the released tables. No harness or service dependencies."""
import csv
import itertools as it
import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
MODELS = ('gpt-6-sol', 'gpt-6.2-sol')
EFFORTS = ('low', 'medium', 'high')
TASKS = ('pretrain-shard-corruption', 'mvcc-lsm-compaction', 'telecom-entity-resolution')
VIG = 'interleaved-vigenere'
BASE = ('native', 'toggle_p', 'remove_q', 'toggle_p_remove_q')
EXTRA = ('V55', 'R44', 'M24', 'R44_M24', 'ALL')
ALPHA = (0, .1, .25, .5, 1)
WEIGHTS = {f'C{a}_{b}': (a, b) for a, b in it.product(ALPHA, (1, 2, 4))}
FIELDS = 'reward fraction tokens uncached cached output visible reasoning seconds steps dispatches tools failed shell compactions hit input_growth'.split()
METRICS = [*FIELDS, *WEIGHTS]
SHARED = ('persistence', 'parallel', 'pq_joint', 'factorial', 'p_when_q', 'q_when_p',
          'q_without_p', 'p_without_q')
LOCAL = (*EXTRA, 'rm_factorial', 'r_marginal', 'm_marginal', 'vrm_without_pq')
EFF_DIFF = [('high', 'low'), ('medium', 'low'), ('high', 'medium')]


def read(name):
    with (DATA / (name + '.csv')).open(encoding='utf-8') as f:
        return list(csv.DictReader(f))


def write(folder, name, rows):
    rows = list(rows)
    folder.mkdir(exist_ok=True, parents=True)
    with (folder / (name + '.csv')).open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def avg(values):
    v = list(values)
    return None if None in v or not v else mean(v)


def minus(a, b):
    return None if None in (a, b) else a - b


def load():
    rows = read('rollouts')
    for r in rows:
        for k in FIELDS + ['cache_write', 'dispatch_tokens', 'unused', 'aux', 'retries']:
            r[k] = float(r[k]) if r[k] else None
        for key, (a, b) in WEIGHTS.items():
            r[key] = (r['uncached'] + r['cache_write'] + a*r['cached'] + b*r['output']
                      if None not in [r[k] for k in ('uncached','cache_write','cached','output')] else None)
    return rows


def arms(model):
    return BASE if model == MODELS[0] else BASE + EXTRA


def coefficients(block, model):
    """Sparse linear maps over condition names. Index the common square by actual P,Q."""
    square = {(r['persistence'], r['parallel']): k for k, r in block.items() if k in BASE}
    a, b, c, d = [square[i] for i in it.product(('absent', 'present'), repeat=2)]
    out = dict(persistence={d:.5, b:-.5, c:.5, a:-.5}, parallel={d:.5, c:-.5, b:.5, a:-.5},
               pq_joint={d:1,a:-1}, factorial={d:1,c:-1,b:-1,a:1},
               p_when_q={d:1,b:-1}, q_when_p={d:1,c:-1}, q_without_p={b:1,a:-1},
               p_without_q={c:1,a:-1})
    if model == MODELS[1]:
        r, m, j = 'R44', 'M24', 'R44_M24'
        out.update({k:{d:1,k:-1} for k in EXTRA})
        out.update(rm_factorial={d:1,r:-1,m:-1,j:1}, r_marginal={d:.5,r:-.5,m:.5,j:-.5},
                   m_marginal={d:.5,r:.5,m:-.5,j:-.5}, vrm_without_pq={a:1,'ALL':-1})
    return out


def check_design(rows):
    expected = {(t,m,e,k) for t,m,e in it.product(TASKS,MODELS,EFFORTS) for k in arms(m)}
    keys = [(r['task'],r['model'],r['effort'],r['condition']) for r in rows]
    expected |= {(VIG,MODELS[1],'low',k) for k in arms(MODELS[1])}
    if set(keys) != expected or len(keys) != len(expected):
        raise ValueError('Incomplete or duplicated design')
    for r in rows:
        p = (r['model']==MODELS[1]) != (r['condition'] in ('toggle_p','toggle_p_remove_q','ALL'))
        q = r['condition'] not in ('remove_q','toggle_p_remove_q','ALL')
        states = ('absent','present')
        if (r['persistence'],r['parallel']) != (states[p],states[q]) or r['repetition']!='1':
            raise ValueError('Treatment mismatch')
        if (r['cohort']=='primary') != (r['task'] in TASKS):
            raise ValueError('Cohort mismatch')


def matched(rows):
    check_design(rows)
    blocks = defaultdict(dict)
    for r in rows:
        blocks[r['task'],r['model'],r['effort']][r['condition']] = r
    weights = {}
    for (task,m,e), block in blocks.items():
        for comp, coef in coefficients(block,m).items():
            weights[task,m,e,comp] = {block[k]['cell']:w for k,w in coef.items()}
    def sub(x,y):
        return {**x, **{k:-w for k,w in y.items()}}
    for task,m in it.product(TASKS, MODELS):
        for comp in (SHARED if m==MODELS[0] else SHARED+LOCAL):
            for hi,lo in EFF_DIFF:
                weights[task,m,hi+'-'+lo,comp] = sub(weights[task,m,hi,comp],weights[task,m,lo,comp])
    for task,e,comp in it.product(TASKS, (*EFFORTS, *(u+'-'+v for u,v in EFF_DIFF)), SHARED):
        weights[task,'interaction',e,comp] = sub(weights[task,MODELS[1],e,comp],weights[task,MODELS[0],e,comp])
    index = {r['cell']:r for r in rows}
    for (task,m,e,comp), w in sorted(weights.items()):
        def effect(k):
            if any(index[i][k] is None for i in w):
                return None
            return sum(index[i][k]*v for i,v in w.items())
        yield dict(cohort='primary' if task in TASKS else 'supplementary',task=task,model=m,
                   effort=e,component=comp,weights=json.dumps(w,sort_keys=True,separators=(',',':')),
                   **{k:effect(k) for k in METRICS})


def summary(matches):
    groups = defaultdict(dict)
    for r in matches:
        if r['cohort']=='primary':
            groups[r['model'],r['effort'],r['component']][r['task']] = r
    # Resample whole tasks with the same draw across all contrasts, as in reduced-v1.
    rng = random.Random(20261219)
    draws = [rng.choices(range(3), k=3) for _ in range(2000)]
    for (m,e,c), group in sorted(groups.items()):
        for key in METRICS:
            xs = [group[t][key] for t in sorted(TASKS)]
            center = avg(xs)
            lo = hi = low = high = None
            if center is not None:
                sims = sorted((xs[i]+xs[j]+xs[k])/3 for i,j,k in draws)
                lo,hi = sims[49],sims[1949]
                loo = [mean(pair) for pair in it.combinations(xs,2)]
                low,high = min(loo),max(loo)
            yield dict(model=m,effort=e,component=c,outcome=key,effect=center,
                       bootstrap_low=lo,bootstrap_high=hi,loo_low=low,loo_high=high)


def dominates(x,y,other_x,other_y):
    return x<=other_x and y>=other_y and (x<other_x or y>other_y)


def frontier(rows):
    for m in MODELS:
        groups = defaultdict(list)
        for r in rows:
            if r['cohort']=='primary' and r['model']==m:
                groups[r['effort'],r['condition']].append(r)
        for resource,rating in it.product(('tokens','uncached','reasoning','seconds',*WEIGHTS),('reward','fraction')):
            points = {key:(avg(r[resource] for r in g),avg(r[rating] for r in g)) for key,g in groups.items()}
            valid = all(None not in p for p in points.values())
            for (e,arm),(x,y) in sorted(points.items()):
                efficient = not any(dominates(*v,x,y) for v in points.values()) if valid else None
                yield dict(model=m,effort=e,condition=arm,resource=resource,rating=rating,x=x,y=y,
                           efficient=efficient,**{f'utility_{l}':y-l*x/100000 if valid else None for l in (0,.01,.05,.1)})


def pairs(rows):
    """Direct comparisons, with one row per task and exact control identity."""
    native = {(r['task'],r['model'],r['effort']):r for r in rows if r['condition']=='native'}
    for r in rows:
        if r['condition']=='native':
            continue
        m,arm = r['model'],r['condition']
        efforts = [r['effort']]
        if r['effort']=='high' and not (m==MODELS[0] and 'toggle_p' in arm):
            efforts += ['low','medium']
        for e in efforts:
            ref = native[r['task'],m,e]
            yield dict(cohort=r['cohort'],model=m,task=r['task'],condition=arm,effort=r['effort'],
                       control_effort=e,cell=r['cell'],control=ref['cell'],
                       **{k:minus(r[k],ref[k]) for k in METRICS})



def overall(matches):
    """Descriptive equal-weight averages across the nine task-by-effort blocks."""
    groups = defaultdict(list)
    for row in matches:
        if row['effort'] in EFFORTS and row['cohort']=='primary':
            groups[row['model'],row['component']].append(row)
    for (m,c), group in sorted(groups.items()):
        if len(group)!=9:
            raise ValueError('Missing matched block')
        yield dict(model=m,component=c,blocks=9,**{k:avg(r[k] for r in group) for k in METRICS})


if __name__ == '__main__':
    dest = Path(sys.argv[1]) if len(sys.argv)>1 else ROOT
    observations = load()
    contrasts = list(matched(observations))
    for name, values in [('matched',contrasts),('overall',overall(contrasts)),
                         ('effects',summary(contrasts)),
                         ('pareto',frontier(observations)),('vs_native',pairs(observations))]:
        write(dest/'data',name,values)
