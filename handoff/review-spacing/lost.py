# reruns rw models: slit/noslit with modulus, hot spots; variants of the stop
from lib import *
import json
from mrfoundry.analysis.hot_spots import find_hot_spots
want=[int(x) for x in sys.argv[1].split(',')]; MC=int(sys.argv[2]); 
src=open('rw.py').read().split('for i in range(N):')
rng=np.random.default_rng(424242)
body=src[1].split("    r={'i'")[0]
for i in range(max(want)+1):
    exec("if 1:\n"+body)
    if i not in want: continue
    for t in ((0,t0) if VER=='new' else (t0,)):
        m=mesh(parts(t),rot); a,d=analyze(m,MC); g=a.analysis.generated; s=summ(g,d); hs=find_hot_spots(a.analysis.field)
        e=g.wall_estimate
        print(i,VER,'slit' if t else 'noslit',f'w={w:.1f}',{k:s[k] for k in('h','cells','est','t')},'hidden',e.hidden_thickness_m and round(e.hidden_thickness_m*1e3,1),'M',round(a.modulus.modulus_m*1e3,2),'V',round(a.modulus.volume_m3*1e6,1),'A',round(a.modulus.cooling_area_m2*1e4,1),'HS',[(round(x.inscribed_radius_m*1e3,1),round(x.zone_volume_m3*1e6)) for x in hs.hot_spots],flush=True)
        print('    ',s['w'],[(w_.quantity,w_.value) for w_ in a.modulus.warnings],sorted({w.quantity for w in hs.warnings}|{w.quantity for x in hs.hot_spots for w in x.warnings}))
