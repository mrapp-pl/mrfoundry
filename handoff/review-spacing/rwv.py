from lib import *
import json
# random small features on slit/noslit neck model; estimate only
rng=np.random.default_rng(424242); MC=1_000_000; out=[]
N=int(sys.argv[1])
for i in range(N):
    w=rng.uniform(1.5,14); hh=rng.uniform(w,3*w); L=rng.uniform(1,3)*w; kind=rng.integers(3)
    z=rng.uniform(-20,20-0)*0.5; ang=rng.uniform(0,90) ; rot=None if rng.random()<.4 else tuple(rng.uniform(0,90,3))
    R=rng.uniform(12,30); ro=R+rng.uniform(15,40); H=rng.uniform(30,70); t0=rng.uniform(3,12)
    def parts(t):
        p=[ring(R,ro,H),cyl(R,H*2,(0,0,H/2),turn=t)]
        lo=ro*np.cos(np.pi/24)-3
        if kind==0: b=box((lo,-w/2,z-hh/2),(ro+L,w/2,z+hh/2)); b.apply_transform(trimesh.transformations.rotation_matrix(np.radians(ang),[0,0,1])); p.append(b)
        elif kind==1: b=box((R+4,-w/2,H/2-3),(min(R+4+hh,ro-4),w/2,H/2+L)); p.append(b)
        else:
            p.append(box((ro+L,-ro/2,-H/2),(ro+L+40,ro/2,H/2))); p.append(box((lo,-w/2,z-hh/2),(ro+L+3,w/2,z+hh/2)))
        return p
    r={'i':i,'kind':int(kind),'w':round(w,2),'hh':round(hh,2),'L':round(L,2),'rot':rot is not None}
    for t in ((0,t0) if 'SLITONLY' not in __import__('os').environ else (t0,)):
        g,d=gen(mesh(parts(t),rot),MC); r['s' if t else 'n']=summ(g,d)
    out.append(r)
json.dump(out,open(f'rw_{__import__('os').environ.get('TAG',VER)}.json','w'),default=float)
