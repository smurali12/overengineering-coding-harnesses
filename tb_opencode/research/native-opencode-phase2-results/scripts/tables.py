"""Replace only named tables in results.md using the standalone observations."""
import re
import sys
from pathlib import Path
from statistics import mean

from analyze import (ALPHA, EFFORTS, EXTRA, MODELS, ROOT, TASKS, VIG, arms, frontier,
                     load, matched, overall, pairs, read)

rows = load()
primary = [r for r in rows if r['cohort']=='primary']
matches = list(matched(rows))
effects = {(r['model'],r['component']):r for r in overall(matches)}
names = dict(zip((*MODELS,'interaction'),('GPT-6','GPT-6.2','6.2 − 6')))
labels = dict(persistence='P',parallel='Q',factorial='P × Q',rm_factorial='R × M',pq_joint='Both vs neither')
tables = {}


def table(key, header, values):
    cols = header.split('|')
    def line(fields):
        assert len(fields)==len(cols)
        return '| '+' | '.join(map(str,fields))+' |'
    tables[key]='\n'.join([line(cols),line(['---']*len(cols)),*(line(v) for v in values)])


def number(v, factor=1, places=0):
    return f'{v*factor:,.{places}f}' if abs(v*factor)>1e-8 else f'{0:.{places}f}'


def pp(x):
    return number(x,100,2)


def rate(g):
    return f"{sum(int(r['reward']) for r in g)}/{len(g)}"


def metric(g,k):
    return mean(r[k] for r in g)


def single(m,c,**settings):
    return [r for r in matches if r['cohort']=='primary' and r['model']==m and
            r['component']==c and all(r[k]==v for k,v in settings.items())]


def contrasts(key, pairs_):
    values=[]
    for m,c in pairs_:
        d=effects[m,c]
        values.append([names[m],labels.get(c,c),pp(d['reward']),pp(d['fraction']),
                       number(d['tokens']),number(d['reasoning']),number(d['seconds'],1,1)])
    table(key,'Model|Contrast|Success pp|Fraction pp|Tokens|Reasoning|Seconds',values)


def build():
    g6,g62=MODELS
    by_task=[]
    settings=[]
    paired=list(pairs(rows))
    for m in MODELS:
        for task in TASKS:
            group=[r for r in primary if r['model']==m and r['task']==task]
            local=[metric([r for r in single(m,c,task=task) if r['effort'] in EFFORTS],'reward')
                   for c in ('persistence','parallel','factorial')]
            by_task.append([names[m],task,rate(group),pp(metric(group,'fraction')), *map(pp,local)])
        for arm in arms(m):
            sub=[r for r in primary if r['model']==m and r['condition']==arm]
            base=[r for r in primary if r['model']==m and r['condition']=='native']
            delta=[r for r in paired if r['cohort']=='primary' and r['model']==m and
                   r['condition']==arm and r['effort']==r['control_effort']]
            settings.append([names[m],arm,rate(sub),pp(metric(sub,'fraction')),number(metric(sub,'tokens')),
                             pp(metric(sub,'tokens')/metric(base,'tokens')-1),
                             number(metric(sub,'seconds'),1,1),
                             sum(r['tokens']<0 and r['reward']>=0 for r in delta) if delta else '—'])
    table('tasks','Model|Task|Official|Mean fraction %|P pp|Q pp|P × Q pp',by_task)
    table('arms','Model|Arm|Official|Fraction %|Mean tokens|Change %|Mean s|Fewer tokens, no binary loss',settings)
    contrasts('shared',[(m,c) for c in ('persistence','parallel','pq_joint') for m in names])
    contrasts('local',[(g62,c) for c in (*EXTRA,'r_marginal','m_marginal','vrm_without_pq')])
    contrasts('factor',[(m,'factorial') for m in names]+[(g62,'rm_factorial')])
    levels=[]
    for c in ('persistence','parallel','V55','R44','M24','R44_M24','ALL'):
        for m in MODELS if c in ('persistence','parallel') else [g62]:
            ends=single(m,c,effort='high-low')
            loo=[metric([r for r in ends if r['task']!=t],'reward') for t in TASKS]
            levels.append([names[m],labels.get(c,c),*(pp(metric(single(m,c,effort=e),'reward'))
                for e in (*EFFORTS,'high-low')),pp(min(loo))+' to '+pp(max(loo))])
    table('levels','Model|Cue|Low|Medium|High|High − low|Omit one task, high − low',levels)
    table('cache','Model|Cue|0|0.1|0.25|0.5|1',
          [[names[m],labels.get(c,c),*(number(effects[m,c][f'C{a}_1']) for a in ALPHA)]
           for c in ('persistence','parallel',*EXTRA)
           for m in (names if c in ('persistence','parallel') else [g62])])
    table('pareto','Model|Effort|Arm|Mean tokens|Success %',
          [[names[v['model']],v['effort'],v['condition'],number(v['x']),pp(v['y'])]
           for v in frontier(rows) if v['resource']=='tokens' and v['rating']=='reward' and v['efficient']])
    table('supp','ID|Condition|Passes / checks|Observed tokens|Active s|End',
          [[r['cell'],r['condition'],f"{round(r['fraction']*6)}/6",number(r['tokens']),
            number(r['seconds'],1,1),r['termination']] for r in rows if r['task']==VIG])
    totals=[]
    for cohort in ('primary','supplementary'):
        group=[r for r in rows if r['cohort']==cohort]
        tests=[v for v in read('verifier') if v['cohort']==cohort]
        totals.append([cohort,rate(group),pp(metric(group,'fraction')),
                       str(sum(v['status']=='passed' for v in tests))+'/'+str(len(tests)),
                       *(number(sum(r[k] for r in group)) for k in
                         ('tokens','uncached','cached','visible','reasoning','steps','dispatches','retries')),
                       number(sum(r['seconds'] for r in group)/3600,1,2)])
    table('cohort','Set|Official|Mean fraction %|Checks|Tokens|Uncached|Reads|Visible|Reasoning|Steps|Dispatches|Retries|Hours',totals)


if __name__=='__main__':
    build()
    text=(ROOT/'results.md').read_text()
    for name,tab in tables.items():
        start=f'<!-- {name} -->'
        end='<!-- end -->'
        text,n=re.subn(start+'.*?'+end,start+'\n'+tab+'\n'+end,text,flags=re.S)
        assert n==1, name
    (Path(sys.argv[1])/'results.md').write_text(text)
