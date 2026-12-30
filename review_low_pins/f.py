from sh import *
from scipy.spatial.transform import Rotation as R
from mrfoundry.mesh.narrow_places import narrowest_low_place,narrowest_place
from mrfoundry.geometry.shells import find_shells
import collections,sys
rng=np.random.default_rng(int(sys.argv[1])); N=int(sys.argv[2])
def normals(M):
    t=M.triangles_m; n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]); return -n/np.linalg.norm(n,axis=1)[:,None]
def pinblock(kind,w,l,h,draft,n):
    # polygon base on a block top, triangulated by extrusion union: use shapely ring for the top
    if kind=='box': P=np.array([(-l/2,-w/2),(l/2,-w/2),(l/2,w/2),(-l/2,w/2)])
    else: a=2*np.pi*(np.arange(n)+.5)/n; P=w/2/np.cos(np.pi/n)*np.c_[np.cos(a),np.sin(a)]
    t=rng.uniform(0,np.pi/2); P=P@np.array([[np.cos(t),np.sin(t)],[-np.sin(t),np.cos(t)]]); ctr=rng.uniform(-15,15,2)
    O=np.array([(-60,-60),(60,-60),(60,60),(-60,60)])*1.; H=50; k=len(P); dr=h*np.tan(np.radians(draft))
    if kind=='box': Q=np.array([(-l/2+dr,-w/2+dr),(l/2-dr,-w/2+dr),(l/2-dr,w/2-dr),(-l/2+dr,w/2-dr)])@np.array([[np.cos(t),np.sin(t)],[-np.sin(t),np.cos(t)]])
    else: Q=P*(1-2*dr/w)
    P=P+ctr; Q=Q+ctr
    V=np.vstack([np.c_[O,np.zeros(4)],np.c_[O,np.full(4,H)],np.c_[P,np.full(k,H)],np.c_[Q,np.full(k,H+h)]]); F=[(0,2,1),(0,3,2)]
    for a in range(4): b=(a+1)%4; F+=[(a,b,4+b),(a,4+b,4+a)]
    for a in range(k): b=(a+1)%k; F+=[(8+a,8+b,8+k+b),(8+a,8+k+b,8+k+a)]
    F+=[(8+k,8+k+a,8+k+a+1) for a in range(1,k-1)]
    ang=lambda X:np.arctan2(*(X-ctr).T[::-1]); ao,ap=ang(O),ang(P); so,sp=np.argsort(ao),np.argsort(ap); a=b=0
    while a<4 or b<k:
        oa,ob=4+so[a%4],4+so[(a+1)%4]; pa,pb=8+sp[b%k],8+sp[(b+1)%k]
        na=ao[so[(a+1)%4]]+2*np.pi*((a+1)//4); nb=ap[sp[(b+1)%k]]+2*np.pi*((b+1)//k)
        if b>=k or (a<4 and na<nb): F.append((oa,ob,pa)); a+=1
        else: F.append((oa,pb,pa)); b+=1
    m=trimesh.Trimesh(V/1e3,F,process=False); assert m.is_watertight and m.is_winding_consistent and m.volume>0,(m.is_watertight,m.volume); return m
def ball(T,p):
    d=np.linalg.norm(trimesh.triangles.closest_point(T,np.repeat(p[None],len(T),0))-p,axis=1).min()
    a,b,c=(T-p).transpose(1,0,2); la,lb,lc=(np.linalg.norm(x,axis=1) for x in(a,b,c))
    om=2*np.arctan2((a*np.cross(b,c)).sum(1),la*lb*lc+(a*b).sum(1)*lc+(b*c).sum(1)*la+(c*a).sum(1)*lb); return d,abs(om.sum())>6
c=collections.Counter(); T=0
for i in range(N):
    kind=rng.choice(['box','gon']); w=rng.uniform(3,16); l=w*rng.uniform(1,4) if kind=='box' else w; n=int(rng.choice([4,5,6,8,12,24,48])); rat=rng.uniform(.3,1.1); h=rat*w; draft=rng.choice([0,0,3,8]); sub=rng.integers(0,3)
    m=pinblock(kind,w,l,h,draft,n)
    for _ in range(sub): m=m.subdivide()
    q=R.random(random_state=rng).as_matrix() if i%2 else np.eye(3); up=q[:,2]
    M=SurfaceMesh.from_arrays(m.vertices@q.T,m.faces); inn=normals(M)
    sp=rng.uniform(1,3*h,3)/1e3 if i%3 else np.full(3,rng.uniform(1,3*h))/1e3; need=.5*np.linalg.norm(up*sp)*1e3
    t=time.perf_counter(); p=narrowest_low_place(M,.030,inn,tuple(sp)); T+=time.perf_counter()-t; q0=narrowest_place(M,.030,inn)
    r=h/need; lab='tall' if rat>.6 else 'half' if rat>.45 else 'low'; hv='high' if r>1.05 else 'edge' if r>.95 else 'under'
    name='low' if p else ('first' if q0 else 'none'); c[lab,hv,'draft%d'%draft,name]+=1
    bad=''
    if p:
        ct=np.array(p.center_m); d,ins=ball(M.triangles_m,ct)
        if not ins or d<.5*p.thickness_m*.975: bad+=' BALL d %.4f'%(d*2e3)
        if not (.93*w*(1-2*np.tan(np.radians(draft))*.6) <=p.thickness_m*1e3<=w*1.09): bad+=' WIDTH'
    if hv=='under' and p and not draft: bad+=' TOOLOW'
    if lab=='tall' and hv=='high' and not p and not q0: bad+=' MISSED'
    if bad: print(kind,'n%d w%.2f l%.2f h%.2f draft%d sub%d need%.2f'%(n,w,l,h,draft,sub,need),'low',p and round(p.thickness_m*1e3,3),'first',q0 and round(q0.thickness_m*1e3,3),bad)
for k in sorted(c): print(*k,c[k])
print('mean time low %.3f'%(T/N))
