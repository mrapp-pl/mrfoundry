from lib import *
# item 6 + 5
for turned in (0,9):
  for rot in (None,(17,31,43),(5,10,15),(45,30,0)):
    for mc in (8_000_000,):
      g,d=gen(mesh([ring(20,50,50),cyl(20,100,(0,0,25),turn=7)],rot,turned),mc); s=summ(g,d); print(VER,turned,rot,mc,{k:s[k] for k in('h','cells','est','gap','n','t','w')},g.estimate_stable,flush=True)
