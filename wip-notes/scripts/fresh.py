import sys,json,numpy as np,mrfoundry.analysis.hot_spots as H,inspect
from cast import prof,box,c
from scipy.spatial.transform import Rotation
from scipy.optimize import linear_sum_assignment as LS
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.analysis.edt_field import distance_field_m
from concurrent.futures import ProcessPoolExecutor as PE
KW={'parallel':1} if 'parallel' in inspect.signature(H.find_hot_spots).parameters else {}
POSE=[(0,0,0)]+[tuple(p) for p in np.random.default_rng(777).uniform(-90,90,(5,3)).round(1)]
def rnd(parts,n=32):
    v,f,e=prof([(p[0],)+tuple(p[1:]) for p in parts]); # square rings -> n-gon rings
    st=[];y=0.;f=[]
    for p in parts: st+=[(y,p[1]),(y+p[0],p[-1])]; y+=p[0]
    a=2*np.pi*(np.arange(n)+.5)/n; V=[(s/2*np.cos(q),yy,s/2*np.sin(q)) for yy,s in st for q in a]
    for k in range(len(st)-1):
        if st[k]==st[k+1]: continue
        for i in range(n):
            A,B,C_,D=n*k+i,n*k+(i+1)%n,n*k+n+(i+1)%n,n*k+n+i; f+=[(A,C_,B),(A,D,C_)]
    m=n*(len(st)-1); f+=[(0,i,i+1) for i in range(1,n-1)]+[(m,m+i+1,m+i) for i in range(1,n-1)]
    v=np.array(V)/1e3;f=np.array(f);u,inv=np.unique(f,return_inverse=True);v,f=v[u],inv.reshape(f.shape); t=v[f]
    vol=np.einsum('ij,ij->',t[:,0],np.cross(t[:,1],t[:,2])); return v,(f if vol>0 else f[:,::-1]),e
# name: (v, f, axis, necks [(lo,hi)] along axis)
N={}
v,f,e=rnd([(48,56),(14,25),(75,26.4),(44,50)]); N['N1']=(v,f,1,[e[1]])
b=lambda x,y,s=46:c(x,y,0,s,s,s)
N['N2']=(*box([b(0,0),b(130,0),b(0,110),b(130,110),c(65,0,0,86,20,20),c(65,110,0,86,26,26),c(0,55,0,22,66,22),c(130,31,0,24,18,24),c(130,46,0,22.6,14,22.6),c(130,71,0,24,38,24)]),None,None)
N['N3']=(*box([b(0,0,50),c(55,0,0,62,22,22),c(75,30,0,22,48,22),c(75,60,0,20.8,14,20.8),c(75,72,0,22,12,22),b(75,100,46)]),1,[(53,67)])
N['N4']=(*box([b(0,0,60)]+[c(sx*60,0,0,62,24,18) for sx in(-1,1)]+[c(0,sy*60,0,24,62,18) for sy in(-1,1)]+[b(sx*112,0,44) for sx in(-1,1)]+[b(0,sy*112,44) for sy in(-1,1)]),None,None)
v,f,e=prof([(40,44),(8,16),(45,17),(8,16),(30,34),(8,16),(45,17),(8,16),(40,44)]); N['N5']=(v,f,1,None)
N['N6']=(*box([b(0,0,54),c(0,70,0,60,88,16),c(0,118,0,60,10,15),c(0,140,0,60,36,16),b(0,180,48)]),1,[(113,123)])
v,f,e=prof([(50,50),(90,28,20),(44,44)]); N['N7']=(v,f,1,None)
v,f,e=prof([(50,50),(100,18),(36,36)]); N['N8']=(v,f,1,None)
def bar(a,d,L,): v,f,e=prof([(2.2*a,2.2*a),(L,a-2*d),(4*a,a),(2*a,2*a)]); return v,f,1,[e[1]]
def run(job):
    key,cast,h,p=job; v,f,ax,necks=cast; R=Rotation.from_euler('xyz',POSE[p],degrees=True).as_matrix(); s=SurfaceMesh.from_arrays(v@R.T,f,merge_vertices=False)
    fl=distance_field_m(generate_voxel_grid(s,h/1e3)); g=fl.grid; a=H.find_hot_spots(fl,**KW); z=a.zones[g.mask]; X=np.array([q.position_m for q in a.hot_spots])@R*1e3; lab=np.array([q.zone for q in a.hot_spots])
    V=np.bincount(z,minlength=lab.max()+1)[lab]*g.voxel_volume_m3*1e6; M=np.array([q.modulus_m for q in H._region_moduli(g,a.zones,lab.tolist(),s)])*1e3; bad=None
    if necks:
        x=((np.asarray(g.origin_m)+(np.argwhere(g.mask)+.5)*np.asarray(g.spacing_m))@R*1e3)[:,ax]; D=float(np.linalg.norm(g.spacing_m))*1e3; mid=[(l+q)/2 for l,q in necks]; own=np.zeros(lab.max()+1,int); own[lab]=np.searchsorted(mid,X[:,ax]); clear=np.ones(len(x),bool)
        for lo,hi in necks: clear&=(x<lo-D)|(x>hi+D)
        bad=100*float((clear&(own[z]!=np.searchsorted(mid,x))).sum())*g.voxel_volume_m3*1e6/V.min()
    return key,h,p,X.tolist(),V.tolist(),M.tolist(),bad
def match(X0,r):
    X=np.array(r[3]); 
    if len(X)!=len(X0): return None
    j=LS(np.linalg.norm(X0[:,None]-X[None],axis=2))[1]; return np.array(r[4])[j],np.array(r[5])[j]
def go(jobs):
    with PE(6) as ex: return list(ex.map(run,jobs,chunksize=1))
