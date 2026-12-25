import json,time; from shapes import *
import mrfoundry.mesh.surface_distance as sd
from mrfoundry.mesh import generate_voxel_grid
print(sd.__file__); mine=json.load(open("mine.json")); D=sd._CELL_DEPTH if hasattr(sd,"_CELL_DEPTH") else 6
for n,(m,h,x) in shapes().items():
    g=generate_voxel_grid(m,h).grid; ix=np.argwhere(g.mask); sp=np.asarray(g.spacing_m); c=np.asarray(g.origin_m)+(ix+.5)*sp
    cd=sd.CellDistance(m,g.spacing_m); d=cd._tree.nearest(c)[0]; t=time.time(); s=cd.search_m(c,d); k=int(s.argmax()); r=mine[n]
    # compared_m: limits just below and above my value, for the voxels whose cell could reach it
    near=np.flatnonzero(d+np.linalg.norm(sp)/2>=r["low"]); lim=r["low"]+np.array([-2,-1,-.5,.5,1,2])*np.linalg.norm(sp)/128
    v=cd.compared_m(c[near],d[near],lim); print(n,"| field %.4f mine %.5f +%.1e | search max %.5f | limits (diag/128 x -2 -1 -.5 .5 1 2): voxels above %s of %d"%(d.max()*1e3,r["low"]*1e3,(r["err"] or np.nan)*1e3,s[k]*1e3,[int((v>l).sum()) for l in lim],len(near)),"exact",x,round(time.time()-t,2),flush=True)
