from lib import *
import json
from mrfoundry.mesh.resolution import hidden_section_warnings
o=json.load(open('rw_old.json'));n=json.load(open('rw_new.json'))
f=lambda s,w: s['est'] is not None and s['est']<1.35*w
lost={a['i']:f(a['n'],a['w']) for a,b in zip(o,n) if f(a['s'],a['w']) and not f(b['s'],a['w'])}
stop=[a['i'] for a in n if 'spacing_m' not in a['s']['w']]
src=open('rw.py').read().split('for i in range(N):')
rng=np.random.default_rng(424242); body=src[1].split("    r={'i'")[0]; c={}
for i in range(100):
    exec("if 1:\n"+body)
    if i not in lost: continue
    g,d=gen(mesh(parts(t0),rot),1_000_000); h=hidden_section_warnings(g.wall_estimate)
    k=(lost[i],bool(h) and h[0].value<1.35e-3*w); c[k]=c.get(k,0)+1
    if h and len(c)<3: print(i,round(w,1),h[0].message[:160])
print('(noslit finds, hidden warning would name wall):',c)
