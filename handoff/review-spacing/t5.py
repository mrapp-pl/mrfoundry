from lib import *
from mrfoundry.analysis.hot_spots import find_hot_spots
for x0 in (50,40):
  m=mesh([box((0,0,0),(x0,50,50)),box((x0+.01,0,0),(100,50,50))],None,6)
  a,d=analyze(m,200_000); g=a.analysis.generated; hs=find_hot_spots(a.analysis.field)
  print(VER,x0,g.grid.shape,'grid vol',round(g.grid.mask.sum()*np.prod(g.grid.spacing_m)*1e6,1),'M',round(a.modulus.modulus_m*1e3,2),'V',round(a.modulus.volume_m3*1e6,1),'A',round(a.modulus.cooling_area_m2*1e4),[w.quantity for w in a.modulus.warnings],'HS',[(round(x.inscribed_radius_m*1e3,1),round(x.zone_volume_m3*1e6)) for x in hs.hot_spots],[(round(p.spacing_m*1e3,2),round(p.fill_check.unresolved_gap_fraction,3),p.selected) for p in g.estimate_passes])
