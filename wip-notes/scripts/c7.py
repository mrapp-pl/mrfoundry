from h import *
from mrfoundry.mesh.surface_distance import CellDistance
tot=bad=0; ex=[]
rng=np.random.default_rng(0)
for t in range(400):
    w=rng.uniform(.4,1.8); x=rng.uniform(.02,.98)*w     # wall 0..w, voxel center at x
    m=bx(((0,0,0),(w,20,20))); off=rng.uniform(-50,50,3)
    v=np.asarray(m.vertices)*1e3+off; m=SurfaceMesh.from_arrays(v/1e3,np.asarray(m.faces),merge_vertices=False)
    c=(np.array([[x,10,10]])+off)/1e3; cd=CellDistance(m,(.002,)*3); d=cd._tree.nearest(c)[0].astype(np.float32).astype(float)
    s=1e3*cd.search_m(c,d)[0]; tot+=1
    if s>w/2+1e-5: bad+=1; ex.append((round(w,2),round(x,2),round(float(s),3), bool(cd.is_above(c,d,w/2e3*1.01)[0])))
print(tot,'aligned thin walls, too high in',bad,'e.g. (wall, center, found, is_above(1.01 r))',ex[:6], 'max factor',max(e[2]/(e[0]/2) for e in ex))
