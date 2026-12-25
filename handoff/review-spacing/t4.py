from lib import *
for x0 in (50,40,33.3,25):
  for gap in (.01,):
    for t in (0,6):
      for mc in (200_000,):
        g,d=gen(mesh([box((0,0,0),(x0,50,50)),box((x0+gap,0,0),(100,50,50))],None,t),mc); s=summ(g,d); print(VER,x0,gap,t,{k:s[k] for k in('h','cells','wall','est','gap','gap_ok','n','w')},g.estimate_stable)
