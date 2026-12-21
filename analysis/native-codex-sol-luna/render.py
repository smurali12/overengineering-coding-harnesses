"""Build a shareable offline HTML report. Figures use the same local assets as the Markdown."""
from pathlib import Path
import csv, html, json, re
from markdown_it import MarkdownIt
from PIL import Image
here=Path(__file__).resolve().parent
md=(here/'README.md').read_text()
body=MarkdownIt('commonmark').enable('table').render(md)
figs=re.findall(r'src="(figures/[^"]+\.png)"',body)
assert len(set(figs))==len(figs)==6
for f in figs:
    path=here/f
    with Image.open(path) as im:
        assert im.width>=2400
        im.verify()
def records(file):
    with (here/'data'/file).open() as stream:return list(csv.DictReader(stream))
rows=records('pairs.csv')
assert len(rows)==36
table=[]
for r in sorted(rows,key=lambda x:int(x['full_order'])):
    def values(arm):
        a=lambda k:float(r[arm+'_'+k])
        return [int(a('order')),f"{a('passed'):.0f}/{a('tests'):.0f}",f"{a('tokens'):,.0f}",f"{a('seconds'):.1f}",int(a('tool_calls'))]
    full,bare=values('full'),values('bare')
    v=[r['task'],r['model'],r['effort']]+[f'{x} / {y}' if i!=1 else f'{x} · {y}' for i,(x,y) in enumerate(zip(full,bare))]
    table.append('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in v)+'</tr>')
body+='<h2>All 36 matched results</h2><p>Full first, bare second in every column. Order numbers refer to the original sequential schedule. Checks are passed / total. Seconds measure the agent segment.</p>'
body+='<table><thead><tr>'+''.join('<th>'+x+'</th>' for x in ['Task','Model','Effort','Order','Checks','Tokens','Seconds','Calls'])+'</tr></thead><tbody>'+''.join(table)+'</tbody></table>'
body=body.replace('<table>','<div class="scroll"><table>').replace('</table>','</table></div>')
assert '/Users/' not in body
style="""
body{margin:0;background:white;color:#1b3045;font:17px/1.63 -apple-system,BlinkMacSystemFont,Arial,sans-serif}
main{margin:auto;max-width:1080px;padding:45px 5vw 90px}h1,h2,h3{line-height:1.14;letter-spacing:-.028em;text-wrap:balance}
h1{font-size:clamp(32px,5vw,55px);margin:.16em 0 .52em}h1+p{color:#2165a6;letter-spacing:.02em;font-size:15px}
h2{margin:1.7em 0 .5em;font-size:30px;border-top:1px solid #c8d8e6;padding-top:1.1em}
h3{font-size:23px;margin-top:1.65em}p,li{max-width:90ch}p,ul{margin:1em auto}li{margin:.68em auto}
.scroll{overflow-x:auto;margin:1.55em 0}table{border-collapse:collapse;width:100%;font-size:14px;line-height:1.4;font-variant-numeric:tabular-nums}
td,th{padding:10px 9px;text-align:right;white-space:nowrap;border-bottom:1px solid #d8e0ea}th{background:#e8f1f8;white-space:normal}
td:first-child,th:first-child{text-align:left}tr:nth-child(even){background:#f5f8fb}
img{display:block;width:100%;height:auto}p:has(img){max-width:100%;margin:2.4em 0;outline:1px solid #dae3eb}
code{font-size:.88em;background:#eff4f7;border-radius:4px;padding:1px 4px}
@media print{body{font-size:10pt}main{padding:0}h1{font-size:25pt}h2{font-size:17pt}h2,h3{break-after:avoid}tr,img,p:has(img){break-inside:avoid}td,th{font-size:7pt;padding:4px} .scroll{overflow:visible}}
"""
(here/'report.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Native Codex | Sol and Luna</title><style>'+style+'</style><main>'+body+'</main></html>')
