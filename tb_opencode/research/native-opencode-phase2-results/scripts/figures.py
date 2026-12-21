"""Render the study figures from the exported observations, without external assets."""
import sys
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
import numpy as np

from analyze import (ALPHA, BASE, EFFORTS, EXTRA, MODELS, ROOT, TASKS, arms, frontier,
                     load, matched, pairs)

BLUE, ORANGE, INK, GREY = '#1768A3', '#C85811', '#182B3C', '#607384'
TEAL, PLUM = '#17856F', '#8453A1'
COLORS = [BLUE, ORANGE, TEAL, PLUM, '#9B473A', '#657800', '#6B6A9F', '#87602A', '#C0406B']
NAMES = ['GPT-6 Sol', 'GPT-6.2 Sol']
TASK_NAMES = ['Shard repair', 'MVCC', 'Telecom']
LABELS = dict(zip((*BASE, *EXTRA), ['Native','Toggle P','Remove Q','Toggle P, remove Q',
              'Verification','Recovery','Correction','Recovery + correction','All five']))
plt.rcParams.update({'font.size':10,'text.color':INK,'axes.labelcolor':INK,
                     'axes.titleweight':'bold','axes.titlepad':9,'axes.edgecolor':'#BBC7CF',
                     'xtick.color':INK,'ytick.color':INK,'axes.spines.right':False,
                     'axes.spines.top':False,'axes.axisbelow':True,'pdf.fonttype':42,
                     'legend.frameon':False,'figure.facecolor':'white'})
ROWS = load()
R = [r for r in ROWS if r['cohort']=='primary']
D = [r for r in matched(ROWS) if r['cohort']=='primary' and r['effort'] in EFFORTS]
DEST = (Path(sys.argv[1]) if len(sys.argv)>1 else ROOT)/'figures'


def value(m,c,k,**filters):
    return mean(x[k] for x in D if x['model']==m and x['component']==c
                and all(x[f]==v for f,v in filters.items()))


def finish(fig, name, title, note, bottom=.17):
    height = fig.get_figheight()
    fig.text(.035,1-.33/height,title,weight='bold',fontsize=15)
    fig.text(.035,1-.61/height,note,color=GREY,fontsize=10)
    fig.tight_layout(rect=(.02,bottom,.99,1-.82/height),w_pad=2)
    (DEST/name).parent.mkdir(exist_ok=True,parents=True)
    fig.savefig(DEST/(name+'.png'),dpi=175)
    fig.savefig(DEST/(name+'.pdf'),metadata={'CreationDate':None,'ModDate':None})
    plt.close(fig)


def generation():
    fig,axes=plt.subplots(1,2,figsize=(10.8,4.9))
    for ax,key,title in zip(axes,('reward','fraction'),('Official success','Fraction of checks passed')):
        labels=[]
        for i,c in enumerate(('persistence','parallel')):
            for j,m in enumerate(MODELS):
                y=3-2*i-j
                for z,t in enumerate(TASKS):
                    ax.scatter(100*value(m,c,key,task=t),y+.17*(1-z),s=42,color=COLORS[z],marker='os^'[z],
                               label=TASK_NAMES[z] if y==3 and ax==axes[0] else None)
                v=100*value(m,c,key)
                ax.scatter(v,y,s=67,marker='D',color=INK,edgecolor='white',
                           label='Mean' if y==3 and ax==axes[0] else None,zorder=5)
                labels.append(('P' if i==0 else 'Q')+'  ·  '+NAMES[j])
        ax.axvline(0,lw=1,color=GREY)
        ax.axhline(1.5,lw=.8,color='#D1DCE0')
        ax.set(yticks=[3,2,1,0],yticklabels=labels,title=title,ylim=(-.5,3.5),
               xlabel='Present − absent (percentage points)')
        ax.grid(axis='x',alpha=.22)
    fig.legend(loc='lower center',ncol=4,bbox_to_anchor=(.5,.025))
    finish(fig,'01-generation','The parallel cue helped more on GPT-6 in these tasks',
           'P = persistence, Q = parallel guidance. Each task averages three efforts and both states of the other cue.')


def effort():
    fig,axes=plt.subplots(2,2,figsize=(9.6,6.7),sharey=True)
    for i,m in enumerate(MODELS):
        for j,c in enumerate(('persistence','parallel')):
            ax=axes[i,j]
            for label,col in [('absent',BLUE),('present',ORANGE)]:
                ys=[100*mean(r['reward'] for r in R if r['model']==m and r['condition'] in BASE and
                             r[c]==label and r['effort']==e) for e in EFFORTS]
                ax.plot(EFFORTS,ys,'o-' if label=='absent' else 's--',color=col,lw=2,
                        markersize=8 if label=='absent' else 5,label=label.title())
            ax.set(ylim=(-7,107),yticks=[0,25,50,75,100],title=NAMES[i]+'  ·  '+c.title(),xmargin=.12)
            ax.grid(axis='y',alpha=.25)
            if not j:
                ax.set_ylabel('Official success (%)')
    fig.legend(*axes[0,0].get_legend_handles_labels(),ncol=2,loc='lower center')
    finish(fig,'02-effort','The effect of guidance changes with reasoning effort',
           'Each point covers six runs at one effort, pairing three tasks across two settings of the other cue.',.09)


def components():
    fig,axes=plt.subplots(1,3,figsize=(11,4.8),sharey=True)
    for ax,k,mul,title in zip(axes,['reward','fraction','tokens'],[100,100,.001],
                              ['Success (pp)','Fraction (pp)','Tokens (thousands)']):
        for j,c in enumerate(EXTRA):
            vals=[mul*value(MODELS[1],c,k,task=t) for t in TASKS]
            ax.hlines(4-j,min(vals),max(vals),color='#ACB8BD',lw=1.6)
            ax.scatter(vals,[4-j+.13,4-j,4-j-.13],c=COLORS[:3],s=32)
            ax.scatter(mean(vals),4-j,color=INK,s=65,marker='D',edgecolor='white',zorder=5)
        ax.axvline(0,color=GREY,lw=1)
        ax.set(yticks=range(5),yticklabels=[LABELS[c] for c in EXTRA[::-1]],ylim=(-.5,4.5),title=title)
        ax.grid(axis='x',alpha=.25)
        ax.xaxis.set_major_locator(MaxNLocator(5))
    fig.legend(handles=[Line2D([],[],marker='D' if i==3 else 'o',color=col,lw=0,label=name)
               for i,(name,col) in enumerate(zip([*TASK_NAMES,'Mean'],[*COLORS[:3],INK]))],
               loc='lower center',ncol=4,bbox_to_anchor=(.5,.02))
    finish(fig,'03-removals','GPT-6.2  /  Correctness and consumption can move together',
           'Native minus removal. Positive values mean more success or more tokens with guidance. Nine pairs per row.')


def tradeoff():
    fig,axes=plt.subplots(1,2,figsize=(11.4,6.2),sharey=True)
    paired=list(pairs(ROWS))
    for i,m in enumerate(MODELS):
        ax=axes[i]
        ax.fill_between([-1,.0],0,8,color='#E6F6F0')
        ax.axvline(0,lw=1,color=GREY)
        ax.axhline(0,lw=1,color=GREY)
        for j,c in enumerate(arms(m)[1:]):
            sub=[z for z in paired if z['cohort']=='primary' and z['model']==m and z['condition']==c
                 and z['effort']==z['control_effort']]
            x=mean(z['tokens'] for z in sub)/1e6
            y=100*mean(z['fraction'] for z in sub)
            ax.scatter(x,y,s=84,color=COLORS[j],marker='os^DpvXh'[j],edgecolor='white',zorder=4)
            dx,dy=[(5,-13),(6,6),(-52,10)][j] if not i else [
                (-41,32),(10,-19),(20,33),(2,-32),(-16,48),(-20,-17),(-46,12),(15,12)][j]
            ax.annotate(({'toggle_p':'−P','remove_q':'−Q','toggle_p_remove_q':'−P −Q'}.get(c,c) if i else LABELS[c]),(x,y),xytext=(dx,dy),textcoords='offset points',fontsize=8.5,
                        arrowprops=dict(arrowstyle='-',color=GREY,lw=.6))
        ax.set(xlim=(-.82,1.63),ylim=(-16,6),title=NAMES[i]+('  ·  removals' if i else ''),xlabel='Change in observed tokens (millions)')
        ax.grid(alpha=.16)
    axes[0].set_ylabel('Change in fractional correctness (pp)')
    finish(fig,'04-paired','Which edits use fewer tokens while retaining correctness?',
           'Edited minus native, nine matched pairs per point. Left is cheaper in tokens. Up means more checks passed.',.04)


def cache():
    fig,axes=plt.subplots(1,2,figsize=(11,5.2))
    labels=['P · 6','P · 6.2','Q · 6','Q · 6.2','V55','R44','M24','R44 + M24','All five']
    keys=[(m,c) for c in ('persistence','parallel') for m in MODELS]+[(MODELS[1],c) for c in EXTRA]
    for ax,alphas,title in zip(axes,([0,.1],ALPHA),('Low read weights','Full sensitivity range')):
        for i,(m,c) in enumerate(keys):
            v=[value(m,c,f'C{a}_1')/1000 for a in alphas]
            ax.plot(alphas,v,marker='osD'[i%3],color=COLORS[i],label=labels[i],ms=4,
                    ls='--' if i in (1,3) else '-')
        ax.axhline(0,color=GREY,lw=.9)
        ax.set(title=title,xlabel='Cache-read weight α',xticks=alphas)
        ax.grid(alpha=.2)
    axes[0].set_ylabel('Guidance effect (thousand weighted tokens)')
    fig.legend(*axes[0].get_legend_handles_labels(),loc='lower center',ncol=5)
    finish(fig,'05-cache','Cache weighting changes the sign of several estimates',
           'Present minus absent at output weight 1. Positive means more weighted tokens with guidance. Axes differ for detail.',.18)


def factorial():
    fig,axes=plt.subplots(1,3,figsize=(11,4.65),sharey=True)
    for i,(m,ax) in enumerate(zip((*MODELS,MODELS[1]),axes)):
        s=[r for r in R if r['model']==m]
        for label,col in [('absent',BLUE),('present',ORANGE)]:
            if i==2:
                names=['R44_M24','M24'] if label=='absent' else ['R44','native']
                groups=[[r for r in s if r['condition']==arm] for arm in names]
            else:
                groups=[[r for r in s if r['condition'] in BASE and r['persistence']==state
                         and r['parallel']==label] for state in ('absent','present')]
            ys=[100*mean(x['reward'] for x in g) for g in groups]
            ax.plot(['Absent','Present'],ys,'o-' if label=='absent' else 's--',color=col,lw=2,
                    markersize=8 if label=='absent' else 5,label='Second cue '+label)
        ax.set(title=['GPT-6  ·  P × Q','GPT-6.2  ·  P × Q','GPT-6.2  ·  R × M'][i],
               xlabel='Recovery (R)' if i==2 else 'Persistence (P)',ylim=(-6,106),xmargin=.2)
        ax.grid(axis='y',alpha=.22)
    axes[0].set_ylabel('Official success (%)')
    fig.legend(*axes[0].get_legend_handles_labels(),loc='lower center',ncol=2)
    finish(fig,'06-factorials','A cue’s estimated effect depends on its background',
           'Second cue is parallel guidance (Q) or mistake correction (M). Each point averages three tasks and three efforts.',.14)


def frontiers():
    points=list(frontier(ROWS))
    for key,label in [('tokens','Observed tokens'),('C0_1','Weighted tokens (α = 0, β = 1)'),('seconds','Active seconds')]:
        fig,axes=plt.subplots(2,2,figsize=(10,7),sharex=True,sharey=True)
        for i,m in enumerate(MODELS):
            for ax,rating in zip(axes[i],('reward','fraction')):
                s=[x for x in points if x['resource']==key and x['model']==m and x['rating']==rating]
                line=sorted((x['x'],x['y']) for x in s if x['efficient'])
                ax.plot(*zip(*line),':',color=GREY)
                for x in s:
                    j=arms(m).index(x['condition'])
                    ax.scatter(x['x'],x['y'],color=COLORS[j],marker='o^s'[EFFORTS.index(x['effort'])],
                               s=48,edgecolor=INK if x['efficient'] else 'white')
                ax.set(ylim=(-.06,1.07),title=NAMES[i]+(' · official' if rating=='reward' else ' · fractional'))
                ax.grid(alpha=.18)
                if i:
                    ax.set_xlabel(label)
        fig.legend(handles=[Line2D([],[],marker='o',color=COLORS[i],lw=0,label=LABELS[c])
                  for i,c in enumerate((*BASE,*EXTRA))],loc='lower center',ncol=5,fontsize=8.7)
        finish(fig,'supplementary/frontier-'+key,'Within-model frontier  /  '+label,
               'Three-task means. Low = circle, medium = triangle, high = square. Dark outlines mark nondominated points.',.13)


if __name__=='__main__':
    generation()
    effort()
    components()
    tradeoff()
    cache()
    factorial()
    frontiers()
