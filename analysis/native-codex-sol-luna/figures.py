"""Render static figures from verified numeric exports, without trial access."""
from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter,FuncFormatter
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
root=Path(__file__).resolve().parent
def get(f):return pd.read_csv(root/'data'/(f+'.csv'))
p,s,e,oc=map(get,['pairs','summary','effects','opencode'])
plt.rcParams.update({'font.size':11,'font.family':'DejaVu Sans','axes.spines.top':False,'axes.spines.right':False,
'axes.spines.left':False,'axes.edgecolor':'#bac7d0','axes.titleweight':'bold','axes.titlelocation':'left',
'axes.titlepad':13,'axes.labelpad':8,'axes.labelcolor':'#304157','text.color':'#192c40','axes.titlecolor':'#192c40',
'xtick.color':'#425469','ytick.color':'#425469','xtick.major.size':0,'ytick.major.size':0,'pdf.fonttype':42})
F,B,I,L,G='#2165A6','#CA591C','#18344E','#50647A','#DFE6EC'
M=['gpt-6.2-sol','gpt-6-luna']; names=['GPT-6.2 Sol','GPT-6 Luna']
H=['low','medium','high']; ticks=['Low','Medium','High']
tasks=['embedding-drift-monitor','session-window-debug','bun-sourcemap-leak','wal-recovery-ordering','mvcc-lsm-compaction','cargo-flight-dispatch']
tl=['Embedding drift','Session windows','Bun source maps','WAL recovery','MVCC compaction','Cargo dispatch']
def page(n,title,sub,foot):
    f=plt.figure(figsize=(12,6.8))
    f.text(.036,.942,('OVERVIEW' if n==0 else f'{n:02}')+'    /    NATIVE CODEX     •     SOL AND LUNA',color=F,fontsize=10,weight='bold')
    f.text(.036,.876,title,fontsize=20,weight='bold')
    f.text(.036,.822,sub,fontsize=11.5,color=L)
    f.text(.036,.045,foot,fontsize=10,color=L)
    f.add_artist(Line2D([.036,.965],[.09,.09],transform=f.transFigure,color=G))
    return f
def grid(ax,axis='y'):
    ax.set_axisbelow(True);ax.grid(axis=axis,color=G,linewidth=.85)
def finish(f,name):
    f.savefig(root/'figures'/(name+'.png'),dpi=220)
    f.savefig(root/'figures'/(name+'.pdf'),dpi=220,metadata={'CreationDate':None,'ModDate':None})
    plt.close(f)

def combined():
    f=page(0,'Bare reduces token use across all six settings',
      'Each row covers six matched tasks. Positive values indicate lower token use with bare or higher fractional scores with full.',
      'Bars show 95% task-block bootstrap intervals. Input includes cached tokens. The last column counts complete solves out of six.')
    left=f.add_axes([.195,.20,.278,.50])
    right=f.add_axes([.582,.20,.25,.50])
    for ax,title,limits,xt,fmt in [
        (left,'Token saving with bare',(-2,80),[0,20,40,60,80],PercentFormatter(100)),
        (right,'Score gap, full − bare',(-22,27),[-20,-10,0,10,20],FuncFormatter(lambda x,_:f'{x:g}'))]:
        ax.set(xlim=limits,ylim=(5.6,-.6),yticks=[],xticks=xt)
        ax.set_title(title,fontsize=13,loc='left')
        ax.xaxis.set_major_formatter(fmt)
        ax.axhline(2.5,color=G)
        ax.axvline(0,color=L,lw=1)
        ax.tick_params(pad=7)
        grid(ax,'x')
    left.set_xlabel('Share of full tokens')
    right.set_xlabel('Percentage points')
    f.text(.932,.728,'Solves',ha='center',weight='bold',fontsize=12)
    f.text(.932,.692,'Full / bare',ha='center',color=L,fontsize=10)
    for y,(m,h) in enumerate((m,h) for m in M for h in H):
        row=s.query("model==@m and effort==@h and task=='all'").iloc[0]
        stats=e.query("comparison=='arm' and model==@m and effort==@h").set_index('metric')
        pos=left.transData.transform((0,y))
        fy=f.transFigure.inverted().transform(pos)[1]
        f.text(.038,fy,m.split('-')[-1].title()+'   ·   '+h.title(),va='center',weight='bold')
        f.text(.932,fy,f'{row.full_reward*6:.0f} / {row.bare_reward*6:.0f}',ha='center',va='center')
        for ax,k,col in [(left,'tokens',B),(right,'frac',F)]:
            r=stats.loc[k]
            v,lo,hi=(r[['saving','saving_lo','saving_hi']] if k=='tokens' else r[['delta','lo','hi']])*100
            assert np.isclose(v/100,row.saving_tokens if k=='tokens' else row.delta_frac)
            ax.plot([lo,hi],[y,y],lw=2,color=col,solid_capstyle='round')
            ax.scatter(v,y,color=col,s=54,zorder=3)
            text=f'{v:.1f}%' if k=='tokens' else (f'{v:+.2f}' if v else '0.00')
            ax.text(1.04,y,text,transform=ax.get_yaxis_transform(),va='center',color=col,fontsize=10)
    finish(f,'00-savings-correctness')
def profiles():
    f=page(1,'The solve count is unchanged, but individual tasks switch',
      'Six paired tasks per setting. Points show means. Lines connect the three requested reasoning levels.',
      'Both presets solve 9 of 18 Sol assignments and 1 of 18 Luna assignments. A tied count does not establish equivalence.')
    axs=f.subplots(2,2,sharex=True);f.subplots_adjust(left=.17,right=.96,bottom=.16,top=.713,hspace=.23,wspace=.23)
    for j,m in enumerate(M):
        part=s[(s.model==m)&(s.task=='all')].set_index('effort').loc[H]
        for i,(metric,lim) in enumerate([('reward',(-.41,4.6)),('frac',(49,101))]):
            ax=axs[i,j]; grid(ax)
            if i==0:ax.set_title(names[j],size=13)
            if j==0:ax.set_ylabel(['Solves out of 6','Mean fraction'][i])
            for a,col,mark,style in [('full',F,'o','-'),('bare',B,'s','--')]:
                y=part[a+'_'+metric].to_numpy()*(6 if not i else 100)
                ax.plot(range(3),y,color=col,linestyle=style,marker=mark,lw=2.35,ms=10 if a=='full' else 6,
                  markerfacecolor='white' if a=='full' else col,mew=2 if a=='full' else 1,label=a.title())
            ax.set(xlim=(-.12,2.12),ylim=lim,xticks=range(3),xticklabels=ticks)
            if i:ax.set_yticks(range(50,101,10));ax.yaxis.set_major_formatter(PercentFormatter(100))
            else:ax.set_yticks(range(5))
    axs[0,1].legend(loc='upper right',ncol=2,frameon=False)
    finish(f,'01-effort')
def heatmap():
    f=page(2,'Nine of 36 pairs differ in fractional correctness',
      'Full minus bare, percentage points. Each cell compares two runs on the same task at the same reasoning effort.',
      'Blue favors full, orange favors bare. A star marks a change in official solve status. Verification criteria are weighted equally within each task.')
    axs=f.subplots(1,2);f.subplots_adjust(left=.215,right=.965,bottom=.165,top=.715,wspace=.11)
    cmap=LinearSegmentedColormap.from_list('delta',[B,'#f4f6f8',F])
    for j,m in enumerate(M):
        ax=axs[j];ax.set_title(names[j],size=13)
        v=p[p.model==m].set_index(['task','effort'])
        z=100*v.delta_frac.unstack().loc[tasks,H].to_numpy()
        ax.imshow(z,cmap=cmap,vmin=-42,vmax=42,aspect='auto')
        ax.set(xticks=range(3),xticklabels=ticks,yticks=range(6),yticklabels=tl if j==0 else ['']*6)
        ax.tick_params(pad=8)
        for y,t in enumerate(tasks):
            for x,h in enumerate(H):
                r=v.loc[(t,h)];a=z[y,x];st=' *' if r.delta_reward else ''
                ax.text(x,y,(f'{a:+.1f}' if a else '0')+st,ha='center',va='center',
                    color='white' if abs(a)>26 else (I if a else '#708395'),weight='bold' if a else 'normal',fontsize=12)
        for b in np.arange(.5,6):ax.axhline(b,color='white',lw=2)
        for b in [.5,1.5]:ax.axvline(b,color='white',lw=2)
    finish(f,'02-task-effects')
def paired():
    f=page(3,'Bare uses fewer reported tokens in 33 of 36 pairs',
      'One point per matched pair. Points below the diagonal favor bare on token consumption. Both axes use the same logarithmic scale.',
      'Token totals include cached input and count reasoning once within output. Labels identify selected task and effort combinations.')
    axs=f.subplots(1,2);f.subplots_adjust(left=.105,right=.967,bottom=.195,top=.70,wspace=.21)
    for j,m in enumerate(M):
        ax=axs[j];z=p[p.model==m]
        ax.set_title(names[j]+'   ·   18 pairs',size=13)
        ax.set_xscale('log');ax.set_yscale('log');ax.set(xlim=(27500,1550000),ylim=(27500,1550000))
        for a in [ax.xaxis,ax.yaxis]:
            a.set_ticks([40000,100000,250000,500000,1000000])
            a.set_major_formatter(FuncFormatter(lambda v,_: f'{v/1000:.0f}k' if v<1e6 else '1M'))
            a.set_ticks([],minor=True)
        grid(ax,'both');ax.plot([27500,1550000],[27500,1550000],color='#8D9EAB',lw=1.3,ls='--')
        for sign,c,marker,lab in [(0,'#78899b','o','Equal fraction'),(1,F,'^','Full higher'),(-1,B,'v','Bare higher')]:
            a=z[np.sign(z.delta_frac)==sign]
            ax.scatter(a.full_tokens,a.bare_tokens,s=86 if sign else 64,marker=marker,color=c,edgecolor='white',lw=.9,label=lab,zorder=5)
        for order,label,offset in ([(29,'Bun · high',(-65,-68)),(5,'Drift · high',(-90,19))] if not j else [(33,'Bun · medium',(100,4)),(20,'Session · low',(-73,22))]):
            a=z[z.full_order==order].iloc[0];ax.annotate(label,(a.full_tokens,a.bare_tokens),xytext=offset,textcoords='offset points',fontsize=9.5,
            arrowprops={'arrowstyle':'-','color':L,'shrinkB':6})
        ax.set_xlabel('Full tokens')
        if j==0:ax.set_ylabel('Bare tokens')
        else:ax.legend(frameon=True,framealpha=1,edgecolor='white',loc='upper left',fontsize=10)
    finish(f,'03-paired-tokens')
def costs():
    f=page(4,'The size of the saving depends on how cache reads count',
      'Percentage reduction from full to bare, relative to full totals. Intervals resample all six tasks as intact blocks across 36 pairs.',
      'The proxy adds uncached input, weighted cached input and total output. Weights are analytical assumptions. Shading and bars show 95% ranges.')
    axs=f.subplots(1,2);f.subplots_adjust(left=.18,right=.956,top=.695,bottom=.222,wspace=.30)
    v=e.query("comparison=='arm' and model=='both' and effort=='all'").set_index('metric')
    a=axs[0];a.set_title('A    Reported measures',size=13)
    labels=['All tokens','Cached input','Uncached input','Output','Reasoning','Agent time','Tool calls']
    for j,k in enumerate(['tokens','cache_tok','uncached','out_tok','reasoning_tok','seconds','tool_calls']):
        x=v.loc[k];a.plot([100*x.saving_lo,100*x.saving_hi],[j,j],color=F,lw=2)
        a.scatter(100*x.saving,j,color=F,s=52,zorder=4)
        a.text(77,j,f'{x.saving:.1%}',fontsize=10,ha='right',va='center')
    a.set(yticks=range(7),yticklabels=labels,ylim=(6.5,-.5),xlim=(-9,79),xticks=[0,20,40,60])
    a.xaxis.set_major_formatter(PercentFormatter(100));a.axvline(0,color=L,lw=.8);grid(a,'x')
    a=axs[1];a.set_title('B    Weighted token proxy',size=13)
    w=[0,.1,.25,.5,1]
    z=v.loc[['proxy_'+str(v) for v in w]]
    a.fill_between(w,100*z.saving_lo,100*z.saving_hi,color=F,alpha=.13)
    a.plot(w,100*z.saving,marker='o',ms=7,color=F,lw=2.4)
    for i,xx in enumerate(w):
        a.annotate(f'{z.saving.iloc[i]:.1%}',(xx,100*z.saving.iloc[i]),xytext=(0,10),textcoords='offset points',ha='center',fontsize=10)
    a.set(xticks=w,xticklabels=['0','.1','.25','.5','1'],xlabel='Weight on cached input',ylim=(0,66),xlim=(-.06,1.07))
    a.yaxis.set_major_formatter(PercentFormatter(100));grid(a)
    finish(f,'04-accounting')
def history():
    f=page(5,'Token savings vary across native harness interventions',
        'GPT-6.2 Sol only. Positive values indicate lower consumption after removal. Each comparison uses its own native reference.',
        'Different tasks, tools, budgets and instruction changes prevent pooling. MVCC is the sole shared task between Codex and OpenCode Phase 2.')
    ax=f.add_axes([.35,.21,.598,.53])
    z=oc.iloc[[0,11,6,4,10]].copy()
    assert z.n.tolist()==[18,4,9,3,3]
    labels=['Codex · bare  (18)','OpenCode · persistence off  (4)','OpenCode · five spans off  (9)','Codex · bare  (3)','OpenCode · five spans off  (3)']
    ypos=np.array([0,1,2,3.7,4.7])
    ax.set(yticks=ypos,yticklabels=labels,ylim=(5.18,-.56),xlim=(-31,78),xticks=[-20,0,20,40,60])
    ax.axvline(0,color=L,lw=1);grid(ax,'x');ax.xaxis.set_major_formatter(PercentFormatter(100))
    for y,(_,r) in zip(ypos,z.iterrows()):
        for k,off,c in [('saving',-.14,F),('ex_cache_saving',.14,B)]:
            a=100*r[k];ax.barh(y+off,a,height=.24,color=c)
            ax.text(a+(1.25 if a>=0 else -1.25),y+off,f'{a:+.1f}%',color=I,fontsize=9.5,ha='left' if a>=0 else 'right',va='center')
    ax.axhline(2.67,xmin=-.495,xmax=1,clip_on=False,color=G)
    ax.text(-65,3.06,'MVCC ONLY',color=L,fontsize=10,weight='bold')
    f.text(.067,.755,'STUDY SAMPLE  (PAIRS)',color=L,weight='bold',fontsize=10)
    for xx,c,label in [(.38,F,'All reported tokens'),(.64,B,'Cached input excluded')]:
        f.text(xx,.755,'■  '+label,color=c,fontsize=11)
    finish(f,'05-opencode')
if __name__=='__main__':
    for chart in (combined,profiles,heatmap,paired,costs,history):
        chart()
