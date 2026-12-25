"""Compare voxel counts of both paints with the program's, drop the changed draws from the results."""
import json,math,numpy as np
import blocks3 as N, blocks3_old as O
from mrfoundry.mesh import *
from mrfoundry.geometry import SurfaceMesh,t0 as T0
from mrfoundry.mesh.voxelization import fill_material
from mrfoundry.mesh.alignment import GridLayout
def prog(q,u,sp,off,sand):
    ax=N.grid(q,sp,off,sand); g=generate_voxel_grid(SurfaceMesh.from_arrays(*(lambda b:(b.vertices,b.faces))(T0.boxes_union_mesh([((-q["casting"][0]*u/2,-q["casting"][1]*u/2,0.),(q["casting"][0]*u/2,q["casting"][1]*u/2,q["casting"][2]*u))])),merge_vertices=False)).grid
    lay=GridLayout(origin_m=tuple((a[0]-s/2)*u for a,s in zip(ax,sp)),spacing_m=tuple(s*u for s in sp),shape=tuple(len(a) for a in ax),alignment=g.alignment,padding_voxels=0); b=0; out=[]
    for k in ("casting","neck","riser"):
        l,w,h=q[k]
        if h: m=T0.boxes_union_mesh([((-l*u/2,-w*u/2,b*u),(l*u/2,w*u/2,(b+h)*u))]); out.append(fill_material(np.asarray(m.vertices)[np.asarray(m.faces)],lay,None).grid.mask)
        b+=h
    r=np.logical_or.reduce(out[1:])&~out[0]; return [int(out[0].sum()),int(r.sum())]
done={json.loads(l)["i"]:l for l in open("blocks_joint_old_paint.jsonl")}; ch=[]; bad=[]
for i in range(100):
    rng=np.random.default_rng([4417,i]); mat=N.materials(rng); u=N.lu(rng,5e-4,2.5e-3); q=N.sizes(rng,i%2==1); sp,off=N.auto(q,u); sand=6*min(sp); g=N.grid(q,sp,off,sand)
    n,o=[[int((P.paint(q,g)==k).sum()) for k in (1,3)] for P in (N,O)]
    if n!=o: ch.append(i)
    if prog(q,u,sp,off,sand)!=n: bad.append((i,n,prog(q,u,sp,off,sand)))
print("changed",len(ch),ch,"new paint differs from the program",bad); print("done",len(done),"done and changed",[i for i in ch if i in done])
open("blocks_joint.jsonl","w").writelines(l for i,l in done.items() if i not in ch); json.dump(ch,open("changed.json","w"))
