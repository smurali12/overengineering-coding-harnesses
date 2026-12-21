"""Numerical changes fail reproduction. Report platform-specific rendering changes separately."""
import csv
from math import isclose
from pathlib import Path
import sys

from PIL import Image, ImageChops
from analyze import ROOT

dest=Path(sys.argv[1])
for name in ('matched','overall','effects','pareto','vs_native'):
    def table(path):
        with (path/'data'/f'{name}.csv').open() as f:
            return list(csv.reader(f))
    a,b=table(ROOT),table(dest)
    if len(a)!=len(b):
        raise ValueError(name+' length')
    for i,(x,y) in enumerate(zip(a,b),1):
        if len(x)!=len(y):
            raise ValueError(name+' columns')
        for col,(l,r) in enumerate(zip(x,y)):
            if l==r:
                continue
            if a[0][col] in ('cell','control','weights') or not isclose(float(l),float(r),rel_tol=1e-12,abs_tol=1e-9):
                raise ValueError((name,i,col,l,r))
    print(name,len(a)-1,'rows reproduced')
if (ROOT/'results.md').read_text()!=(dest/'results.md').read_text():
    raise ValueError('Results tables differ')
print('Results tables reproduced')
checked=0
for f in sorted((ROOT/'figures').rglob('*.png')):
    out=dest/f.relative_to(ROOT)
    if not out.is_file() or not out.with_suffix('.pdf').read_bytes().startswith(b'%PDF'):
        raise ValueError('Missing figure '+str(f))
    with Image.open(f) as original, Image.open(out) as generated:
        if (original.size!=generated.size or
                ImageChops.difference(original.convert('RGB'),generated.convert('RGB')).getbbox()):
            print('Review rendering difference',f.stem)
        else:
            checked+=1
    if out.with_suffix('.pdf').read_bytes()!=f.with_suffix('.pdf').read_bytes():
        print('PDF bytes differ, inspect rendering or metadata',f.stem)
if len(list((dest/'figures').rglob('*.png')))!=9:
    raise ValueError('Expected nine generated figures')
print('Pixel-identical PNGs:',checked,'of 9')
