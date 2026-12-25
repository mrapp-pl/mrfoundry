from h import *
import itertools
from mrfoundry.mesh.surface_distance import CellDistance, surface_distance
from mrfoundry.mesh import surface_distance as sdm
S={ # bodies: lists of boxes, mm
 'bar':[[((0,0,0),(11,13,24))]],
 'thin wall 1.2 mm on block':[[((0,0,0),(16,16,10)),((7,0,9),(8.2,16,24))]],
 'thin wall 3 mm on block':[[((0,0,0),(16,16,10)),((7,0,9),(10,16,24))]],
 'wall 0.5 on block':[[((0,0,0),(16,16,10)),((7,0,9),(7.5,16,24))]],
 'L':[[((0,0,0),(6,16,24)),((5,0,0),(20,16,5))]],
 'U slit .4':[[((0,0,0),(5,14,20)),((5.4,0,0),(12,14,20)),((0,0,0),(12,14,4))]],
 'two bodies .2':[[((0,0,0),(9,12,16))],[((9.2,0,0),(20,12,16))]],
 'plate 1.0':[[((0,0,0),(24,20,1.0))]],
}
rng=np.random.default_rng(1); tot=0
for name,bodies in S.items():
  ms=[bx(*b) for b in bodies]
  import trimesh
  sol=trimesh.util.concatenate(ms) if len(ms)>1 else ms[0]
  for h in ((2,2,2),(2,1.4,2.6)):
   res=[]
   for pose in [(25,-40,33),(1,2,3),(0,0,0),(7,11,15)]:
    turn=Rotation.from_euler('xyz',pose,degrees=True)
    m=SurfaceMesh.from_arrays(turn.apply(np.asarray(sol.vertices))+rng.uniform(0,.002,3)*0,np.asarray(sol.faces),merge_vertices=False)
    try: gr=generate_voxel_grid(m,tuple(x/1e3 for x in h) if h[0]!=h[1] else h[0]/1e3).grid
    except Exception as e: print(name,h,'grid',type(e),e); break
    sp=np.asarray(gr.spacing_m); c=np.asarray(gr.origin_m)+(np.argwhere(gr.mask)+.5)*sp
    d=surface_distance(gr,m).distance_m[gr.mask].astype(float)
    cd=CellDistance(m,gr.spacing_m,parallel=2)
    n=21; t=np.linspace(-.5,.5,n); sm=np.array(list(itertools.product(t,repeat=3)))*sp
    diag=np.linalg.norm(sp)
    own=turn.inv().apply(c)*1e3
    pts=(c[:,None]+sm).reshape(-1,3); po=turn.inv().apply(pts)*1e3
    dist=cd._tree.nearest(pts,threads=2)[0].reshape(len(c),-1)
    ub=cd._highest_possible_m(c); viol_ub=(dist*0)
    ins=np.zeros((len(c),len(sm)),bool)
    for b in bodies:
        A=np.zeros(len(c),bool);Q=np.zeros(len(po),bool)
        for lo,hi in b:
            A|=np.all((own>=np.array(lo)-1e-9)&(own<=np.array(hi)+1e-9),1); Q|=np.all((po>=np.array(lo))&(po<=np.array(hi)),1)
        ins|=A[:,None]&Q.reshape(len(c),-1)
    val=np.where(ins,dist,-1); low=np.maximum(val.max(1),d)   # lower bound of truth
    high=low+.5*diag/(n-1)
    ubbad=(dist.max(1)>ub+1e-9).sum()
    miss=0;false=0;worst=0
    for lim in np.linspace(0.02*low.max(),low.max()*1.001,14):
        ab=cd.is_above(c,d,float(lim)); 
        ms_=~ab&(low>lim+diag/128+1e-8); miss+=ms_.sum(); worst=max(worst,(low[ms_]-lim).max() if ms_.any() else 0)
        false+=(ab&(high<lim-1e-8)).sum(); tot+=len(c)
    s=cd.search_m(c,d); 
    res.append((pose,len(c),'ub<dist',int(ubbad),'missed',int(miss),f'worst {worst*1e3:.3f} mm','false above',int(false),'search too high',int((s>high+1e-8).sum()),f'search max low {1e3*(low-s).max():.3f}'))
   for r in res: print(name,h,*r,flush=True)
print('comparisons',tot)
