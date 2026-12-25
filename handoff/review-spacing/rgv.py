from lib import *
import json
N=int(sys.argv[1]); seed=int(sys.argv[2]); rng=np.random.default_rng(seed); out=[]
def rs(p,ax,deg): p.apply_transform(trimesh.transformations.rotation_matrix(np.radians(deg),ax)); return p
def inv(p): q=p.copy(); q.faces=q.faces[:,::-1]; return q
def slotU(w,rng):
    l,r=50-w/2,50+w/2
    o=1e-3*np.array([(0,0),(100,0),(100,60),(r,60),(r,20),(l,20),(l,60),(0,60)]); n=8
    lo=np.c_[o,np.zeros(n)]; cap=np.array([(0,1,5),(1,4,5),(1,2,4),(2,3,4),(0,5,7),(5,6,7)])
    s=[t for i,j in itertools.pairwise([*range(n),0]) for t in ((i,j,j+n),(i,j+n,i+n))]
    return trimesh.Trimesh(np.vstack([lo,lo+[0,0,.05]]),np.vstack([cap[:,::-1],cap+n,s]),process=False)
for i in range(N):
    kind=int(rng.integers(7)); mc=int(rng.choice([200_000,500_000,1_000_000]))
    fin=100*(1.0/mc)**(1/3)*0.9
    g=fin*10**rng.uniform(-1.2,0.6); n=int(rng.choice([16,24,48,96])); turn=rng.uniform(0,360/n)
    if kind==0: # sleeve around riser
        R=rng.uniform(12,30); p=[ring(R+g,R+g+rng.uniform(8,30),rng.uniform(30,60),n=n),cyl(R,rng.uniform(60,110),(0,0,15),n=n,turn=turn)]
    elif kind==1: # wedge
        a,b=box((0,0,0),(100,60,40)),box((0,0,40+1e-3),(100,60,80)); v=np.array(b.vertices); m=v[:,2]<.05; v[m,2]+=1e-3*(rng.uniform(0,g)+ (g*rng.uniform(1,8))*v[m,0]/.1); b.vertices=v; p=[a,b]
    elif kind==2: # lens: lying cylinder over a plate
        r=rng.uniform(15,30); c=rs(cyl(r,90,n=n,turn=turn),[0,1,0],90); c.apply_translation([0,0,(r+g*rng.uniform(0,1)+20)*1e-3]); p=[box((-50,-40,-20),(50,40,20)),c]
    elif kind==3: # ball in a cavity
        r=rng.uniform(15,25); q=trimesh.creation.icosphere(subdivisions=int(rng.integers(2,4)),radius=1e-3*(r+g)); s=trimesh.creation.icosphere(subdivisions=int(rng.integers(2,4)),radius=1e-3*r); p=[box((-45,-40,-35),(45,40,35)),inv(q),rs(s,[1,1,0],rng.uniform(0,60))]
    elif kind==4: p=[slotU(g,rng)]
    elif kind==5: # stack of plates with different gaps
        p=[];z=0
        for k in range(int(rng.integers(3,6))):
            h=rng.uniform(12,30); p.append(box((0,0,z),(rng.uniform(40,100),rng.uniform(40,80),z+h))); z+=h+g*rng.uniform(.3,2)
    else: # cone in conical bore ~ cylinder faces of dissimilar facet counts
        R=rng.uniform(15,28); p=[ring(R+g,R+20,40,n=n),cyl(R,80,n=int(rng.choice([18,30,64])),turn=turn)]
    extra=rng.random()<.25
    if extra: p+= [ring(15,30,40,(120,0,0)),cyl(15,70,(120,0,10),turn=6)]
    rot=None if rng.random()<.35 else tuple(rng.uniform(0,90,3)); turned=int(rng.choice([0,0,0,5]))
    m=mesh(p,rot,turned)
    try: gr,d=gen(m,mc); s=summ(gr,d)
    except Exception as e: s={'err':repr(e)}
    out.append(dict(i=i,kind=kind,mc=mc,g=round(g/fin,3),extra=bool(extra),rot=rot is not None,turned=turned,s=s))
json.dump(out,open(f'rg_{seed}_{__import__('os').environ.get('TAG',VER)}.json','w'),default=float)
