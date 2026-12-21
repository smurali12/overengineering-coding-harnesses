"""Rebuild all figures from the recovered numerical tables."""
from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
from matplotlib.ticker import PercentFormatter
from analyze import D,A,M,H
OUT=D.parent/'figures'
plt.rcParams.update({'font.size':11,'font.family':'DejaVu Sans','axes.spines.top':False,
 'axes.spines.right':False,'axes.spines.left':False,'axes.edgecolor':'#bac7d0',
 'axes.titleweight':'bold','axes.titlelocation':'left','axes.titlepad':13,
 'axes.labelpad':8,'axes.labelcolor':'#304157','text.color':'#192c40',
 'xtick.color':'#425469','ytick.color':'#425469','xtick.major.size':0,'ytick.major.size':0,
 'pdf.fonttype':42,'axes.unicode_minus':True})
blue,orange,teal,purple,ink,light,muted='#2165A6','#C4561A','#00796F','#78549A','#18344E','#DFE6EC','#50647A'
cols=[blue,teal,purple,orange]
labs=['Full','Short base','Reduced features','Bare']
e=pd.read_csv(D/'effects.csv').query("scope=='primary' and comparison=='level'")
all_e=e.query("model=='all' and effort=='all'").set_index(['contrast','metric'])
b=pd.read_csv(D/'blocks.csv')
s=pd.read_csv(D/'summary.csv')
def page(n,title,sub,foot):
    f=plt.figure(figsize=(12,6.8))
    f.text(.036,.942,f'{n:02}    /    NATIVE CODEX     •     SOL AND LUNA',color=blue,fontsize=10,weight='bold')
    f.text(.036,.876,title,fontsize=19,weight='bold')
    f.text(.036,.822,sub,fontsize=11,color=muted)
    f.text(.036,.045,foot,fontsize=10,color=muted)
    f.add_artist(Line2D([.036,.965],[.09,.09],transform=f.transFigure,color=light))
    return f
def finish(f,name):
    f.canvas.draw()
    for text in f.findobj(matplotlib.text.Text):
        if text.get_visible() and text.get_text() and text in f.texts:
            box=text.get_window_extent()
            assert box.x1<f.bbox.x1 and box.x0>=0,(name,text.get_text())
    for fmt in ['png','pdf']:
        meta={'CreationDate':None,'ModDate':None} if fmt=='pdf' else {}
        f.savefig(OUT/(name+'.'+fmt),dpi=220,metadata=meta)
    plt.close(f)
def grid(a,axis='x'):
    a.set_axisbelow(True);a.grid(axis=axis,color=light,lw=.85)
def strip(ax,y,r,scale,c,fmt):
    grid(ax)
    l,u=r.lower*scale,r.upper*scale
    ax.plot([r.boot_lo*scale,r.boot_hi*scale],[y,y],color=c,lw=1.7)
    if r.unknown:
        ax.plot([l,u],[y,y],color=c,lw=7,solid_capstyle='butt')
        label=fmt(l)+' to '+fmt(u)
    else:
        ax.scatter(l,y,s=54,color=c,zorder=3)
        label=fmt(l)
    ax.text(.5,y-.19,label,transform=ax.get_yaxis_transform(),ha='center',color=c,fontsize=10,weight='bold')
def overview():
    f=page(1,'Bare used the fewest tokens and tied full on complete solves',
       '36 assignments per preset. Lines show 95% task-bootstrap ranges across six tasks. All rates weight assignments equally.',
       'The thick segment spans possible scores for one unrun WAL suite. Thin lines include this uncertainty. Token totals include cached input.')
    ax=f.subplots(1,3);f.subplots_adjust(left=.196,right=.96,top=.71,bottom=.19,wspace=.26)
    for j,(k,title,lim,scale) in enumerate([('reward','Complete solves',(0,50),100),('frac','Behavioral score',(70,96),100),('tokens','Mean tokens (thousands)',(50,360),.001)]):
        a=ax[j];a.set(xlim=lim,ylim=(3.42,-.62),yticks=range(4),yticklabels=labs if j==0 else ['']*4)
        a.set_title(title,fontsize=12)
        if j<2:a.xaxis.set_major_formatter(PercentFormatter(100,decimals=0))
        for y,arm in enumerate(A):
            r=all_e.loc[arm,k]
            strip(a,y,r,scale,cols[y],lambda z: f'{z:.1f}%' if j<2 else f'{z:.1f}')
    finish(f,'01-overview')
def matrix(f,data,labels,titles,scales,formats):
    axes=f.subplots(1,2); f.subplots_adjust(left=.20,right=.963,top=.70,bottom=.20,wspace=.11)
    for j,(a,vals) in enumerate(zip(axes,data)):
        c=LinearSegmentedColormap.from_list('delta',[orange,'#f3f6f9',blue])
        a.imshow(vals,cmap=c,vmin=-scales[j],vmax=scales[j],aspect='auto')
        a.set(yticks=range(6),yticklabels=labels if j==0 else ['']*6,xticks=range(vals.shape[1]),xticklabels=titles[j][1])
        a.set_title(titles[j][0],size=12)
        a.tick_params(pad=8,labelsize=10)
        for (y,x),v in np.ndenumerate(vals):
            a.text(x,y,formats[j](v),ha='center',va='center',fontsize=11,weight='bold',color='white' if abs(v)>scales[j]*.64 else ink)
        for y in np.arange(.5,5):a.axhline(y,color='white',lw=2)
        for x in np.arange(.5,vals.shape[1]-1):a.axvline(x,color='white',lw=2)
def effort():
    f=page(2,'Token savings were more consistent than solve gains',
      'Each cell compares a reduced preset with full on the same six tasks. Blue favors the reduced preset, orange favors full.',
      'Savings divide by the full token total. A solve difference of one equals 16.7 percentage points. Each model and effort has one run per task.')
    x=s.query("task=='all'").set_index(['model','effort','preset'])
    z=np.array([[(100*(1-x.loc[m,h,a].tokens/x.loc[m,h,'full'].tokens),x.loc[m,h,a].solves-x.loc[m,h,'full'].solves)
        for a in A[1:]] for m in M for h in H])
    t=['Short base','Reduced\nfeatures','Bare']
    matrix(f,[z[:,:,0],z[:,:,1]],[m+'   ·   '+h.title() for m in ['Sol','Luna'] for h in H],
           [('Reported tokens saved',t),('Change in complete solves',t)],[65,1.35],
           [lambda x:f'{x:.1f}%',lambda x:f'{x:+.0f}' if x else '0'])
    finish(f,'02-effort')
def effects():
    f=page(3,'Counting cache reads changes the auxiliary feature estimate',
      'Presence minus absence, averaged over the other factor. Positive values mean more tokens or higher scores. Each row uses 36 blocks.',
      'Thin lines show 95% task-bootstrap ranges. Thick segments bound the missing behavioral score. The last row also captures period differences.')
    axes=f.subplots(1,3); f.subplots_adjust(left=.207,right=.967,bottom=.19,top=.68,wspace=.28)
    for j,(name,k,scale,lim) in enumerate([('Reported tokens (k)','tokens',.001,(-70,145)),('Excluding cache (k)','proxy0',.001,(-4,6)),('Behavioral score (pp)','frac',100,(-16,16))]):
        a=axes[j];a.set(xlim=lim,ylim=(2.43,-.57),yticks=range(3),yticklabels=['Base instructions','Auxiliary features','Interaction'] if not j else ['']*3)
        a.set_title(name,fontsize=12);a.axvline(0,color=muted,lw=1)
        for y,label in enumerate(['base','aux','interaction']):
            strip(a,y,all_e.loc[label,k],scale,[blue,orange,muted][y],lambda x:f'{x:+.1f}')
    finish(f,'03-effects')
def interactions():
    f=page(4,'The two single removals yielded the fewest complete solves',
      'Each point represents 36 assignments. The full and bare presets ran earlier. The two single removals ran later.',
      'Each line crosses periods. A common shift between periods can produce an apparent interaction even if the two factors act independently.')
    axes=f.subplots(1,2);f.subplots_adjust(left=.108,right=.94,top=.65,bottom=.196,wspace=.32)
    for j,(k,title,lim,scale) in enumerate([('reward','Complete solves out of 36',(6.9,11),36),('tokens','Mean reported tokens (thousands)',(90,320),.001)]):
        a=axes[j];a.set(xlim=(-.24,1.28),ylim=lim,xticks=[0,1],xticklabels=['Short base','Native base'])
        grid(a,'y');a.set_title(title,size=12)
        for names,c,style,marker,label in [(['no_instructions','full'],blue,'-','o','Native features'),(['bare','no_tools'],orange,'--','s','Reduced features')]:
            v=[all_e.loc[n,k].estimate*scale for n in names]
            a.plot([0,1],v,color=c,lw=2.3,ls=style,marker=marker,ms=8,label=label)
            for i,u in enumerate(v):
                a.annotate(str(round(u)) if j==0 else f'{u:.1f}',(i,u),xytext=(0,11),textcoords='offset points',ha='center',color=c,weight='bold')
        if j==0:a.set_yticks(range(7,12))
    f.legend(*axes[0].get_legend_handles_labels(),loc='center',bbox_to_anchor=(.5,.756),ncol=2,frameon=False)
    finish(f,'04-interactions')
def tasks():
    f=page(5,'The token interaction changes sign across tasks',
       'Each row averages six model–effort blocks. Positive values indicate more tokens or more solves with the factor present.',
       'Base and features are marginal effects. Interaction equals full + bare − short base − reduced features. Execution period is confounded with it.')
    order=['embedding-drift-monitor','session-window-debug','bun-sourcemap-leak','wal-recovery-ordering','mvcc-lsm-compaction','cargo-flight-dispatch']
    vars=['base','aux','interaction'];cols=['Base','Features','Interaction']
    z=[b[b.metric==k].groupby('task')[vars].mean().loc[order].values*t for k,t in [('tokens',.001),('reward',100)]]
    matrix(f,z,['Embedding drift','Session windows','Bun source maps','WAL recovery','MVCC compaction','Cargo dispatch'],
           [('Mean token effect (thousands)',cols),('Solve effect (percentage points)',cols)],[190,36],
           [lambda v:f'{v:+.1f}' if v else '0']*2)
    finish(f,'05-tasks')
def cache():
    f=page(6,'Auxiliary removal raises consumption when cache reads have zero weight',
      'Each series compares a preset with full across 36 matched blocks. Bars show 95% task-bootstrap intervals.',
      'Input cache weights are analytical choices. Output and uncached input keep unit weight. These are not prices or measured compute.')
    a=f.add_axes([.107,.185,.72,.555])
    grid(a,'y')
    a.axhline(0,color=muted,lw=1)
    data=pd.read_csv(D/'savings.csv').query("model=='all' and effort=='all'")
    keys=['proxy0','proxy10','proxy25','proxy50','tokens']
    for i,marker in enumerate(['s','D','o'],1):
        arm=A[i]
        r=data[data.preset==arm].set_index('metric').loc[keys]
        x=np.arange(5)+(i-2)*.075
        y=100*r.saving
        a.errorbar(x,y,yerr=[y-100*r.lo,100*r.hi-y],color=cols[i],capsize=4,
                   lw=2,elinewidth=1.3,marker=marker,ms=6)
        a.text(x[-1]+.10,y.iloc[-1],labs[i],color=cols[i],va='center',weight='bold',fontsize=10)
    a.set(xlim=(-.29,4.27),ylim=(-17,64),xticks=range(5),
          xticklabels=['0','0.10','0.25','0.50','1.00'],xlabel='Weight on cached input (discrete scenarios)',
          ylabel='Savings relative to full')
    a.yaxis.set_major_formatter(PercentFormatter(100,decimals=0))
    finish(f,'06-cache')

if __name__=='__main__':
    for fn in (overview,effort,effects,interactions,tasks,cache):fn()
