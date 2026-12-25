from lib import *
import sys
from mrfoundry.analysis.hot_spots import find_hot_spots
MC=int(sys.argv[1]) if len(sys.argv)>1 else 3_000_000
slits=lambda t:[ring(20,50,50),cyl(20,100,(0,0,25),turn=t)]
# second block 100..160 beside ring, bridge overlapping both parts
def bridge(w,h,t): return slits(t)+[box((70,-30,-25),(130,30,25)), box((40,-w/2,-h/2),(75,w/2,h/2))]
ov=lambda t,*extra: slits(t)+list(extra)
M={
 'plain':lambda t:slits(t),
 'fin 3x20x20':lambda t:ov(t,box((40,-1.5,-10),(68,1.5,10))),
 'fin 2x12x10':lambda t:ov(t,box((40,-1,-6),(58,1,6))),
 'fin 5x15x15':lambda t:ov(t,box((40,-2.5,-7),(63,2.5,8))),
 'rib on top 2x4x30':lambda t:ov(t,box((25,-1,20),(45,1,29))),
 'bridge 4x20':lambda t:bridge(4,20,t),
 'bridge 8x8':lambda t:bridge(8,8,t),
 'bridge 12x12':lambda t:bridge(12,12,t),
 'bridge 6x6':lambda t:bridge(6,6,t),
 'bridge 3x10':lambda t:bridge(3,10,t),
}
for name,f in M.items():
  for t in (0,7):
    m=mesh(f(t)); a,d=analyze(m,MC); g=a.analysis.generated if hasattr(a.analysis,'generated') else None
    if g is None: print(dir(a.analysis)); sys.exit()
    s=summ(g,d); hs=find_hot_spots(a.analysis.field)
    print(VER,name,'slit' if t else 'noslit',{k:s[k] for k in ('h','cells','wall','est','surf','thin','t')}, 'M',a.modulus.modulus_m and round(a.modulus.modulus_m*1e3,2),'V',round(a.modulus.volume_m3*1e6,1),'A',round(a.modulus.cooling_area_m2*1e4,1),'HS',[(round(x.inscribed_radius_m*1e3,1),round(x.zone_volume_m3*1e6),tuple(np.round(np.array(x.position_m)*1e3).astype(int).tolist())) for x in hs.hot_spots])
    print('     W',s['w'],sorted({w.quantity for w in a.modulus.warnings}),sorted({w.quantity for w in hs.warnings}|{w.quantity for x in hs.hot_spots for w in x.warnings}))
