import sys,time,pickle,resource; X='PINS_DIR'; sys.path.insert(0,X)
import mrfoundry.mesh.narrow_places as N, numpy as np; from cad import *; from mrfoundry.geometry import SurfaceMesh
import trimesh
def inw(m):
    t=m.triangles_m; n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]); l=np.linalg.norm(n,axis=1); return -n/np.where(l>0,l,1)[:,None]
def go(m,l,i):
    a=N.narrowest_place(m,l,i); b=None
    if hasattr(N,'narrowest_low_place'): b=N.narrowest_low_place(m,l if a is None else .98*a.thickness_m,i,(.004,)*3)
    return [p and round(1e3*p.thickness_m,3) for p in(a,b)]
v,f=pickle.load(open(X+'/bores.pkl','rb')); S=[('70 bores',SurfaceMesh.from_arrays(v,f,merge_vertices=False),.028)]
s=trimesh.creation.icosphere(6); b=trimesh.creation.box((.14,)*3); h=s.copy(); h.apply_scale(.05); h.invert(); c=trimesh.util.concatenate([b,h]); S.append(('void',SurfaceMesh.from_arrays(c.vertices,c.faces),.06))
B=box((-150,-150,0),(150,150,30)); S.append(('70 pips',mesh(fuse(B,*[cone((x,y,30),4,3.8,4.6) for x in range(-90,91,20) for y in range(-130,131,40)]),defl=.002,ang=.03),.028))
for n,m,l in S:
    i=inw(m); t=[]
    for _ in range(3): a=time.perf_counter(); r=go(m,l,i); t.append(time.perf_counter()-a)
    print(n,len(m.faces),r,'s',round(min(t),2),'peak MB',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024,flush=True)
