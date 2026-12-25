from lib import *
src=open('rg.py').read(); pre,body=src.split("for i in range(N):"); body=body.split("    try: gr")[0]
want=int(sys.argv[3])
exec(pre.split("import json")[1])
for i in range(want+1): exec("if 1:"+body)
g,d=gen(m,mc); print(VER,[(round(p.spacing_m*1e3,2),p.thinnest_wall_m and round(p.thinnest_wall_m*1e3,1),round(p.fill_check.unresolved_gap_fraction,3),p.selected) for p in g.estimate_passes],g.estimate_stable)
