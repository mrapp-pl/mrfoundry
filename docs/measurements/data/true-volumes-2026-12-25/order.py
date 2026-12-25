"""Study #2480: order of riser and casting on (a) the grid of generate_voxel_grid, fitted to the casting, and (b) a grid fitted to both.
Fictitious materials, sizes in whole units u (0.5 to 3 mm, one u per case), true margin chosen near zero with the reference.
usage: order.py plane|disc|box PART PARTS [SEED]"""
import sys
from extra import *
from mrfoundry.geometry import SurfaceMesh,t0 as T0
from mrfoundry.mesh import generate_voxel_grid
E=1e-3; NUM={"plane":300,"disc":300,"box":90}; NEAR=8.
lu3=lambda rng:float(np.exp(rng.uniform(math.log(5e-4),math.log(3e-3))))
def alpha(c): return max(c["sand"].conductivity_w_per_m_k)/min(c["sand"].specific_heat_j_per_kg_k)/c["sand"].density_kg_per_m3
def run_sp(ids,sp,c,g=None,end=1e7):
    st.POUR_K=c["pour"]; d=MaterialDomain(ids.astype(np.uint8),(0.,0.,0.),tuple(sp),a4.T_,DEFAULT_ALIGNMENT); box={}
    def factory(p): box["s"]=NativeUpdateStep(p) if g is None else Step(p,g); return box["s"]
    kw=dict(initial=st.InstantFill(pour_temperature_k=c["pour"],mold_temperature_k=300.),outer=st.OuterConditions({s:st.Adiabatic() for s in Side})); mats=st.solver_materials(c["metal"],c["sand"],c["h"]); dt=None
    if g is not None: st.simulate_solidification(d,mats,settings=st.RunSettings(1e-9),update_step=factory,**kw); dt=.5*box["s"].limit
    t=st.simulate_solidification(d,mats,settings=st.RunSettings(end,time_step_s=dt,stop_when_solid=True),update_step=factory,**kw).solidification_time_s
    return [float(t[ids==1].max()),float(t[ids==3].max())]   # nan if not solid at the end
def ids_of(kind,q,sp,org,n):
    """Material by voxel center; sizes in m. Casting centered in x and y with its bottom at z = 0."""
    L,W,H,l,w,h=[v*E for v in q]; x,y,z=[org[a]+(np.arange(n[a])+.5)*sp[a] for a in range(3)]; a=np.full(tuple(n),2)
    x=x[:,None,None]; y=y[None,:,None]; z=z[None,None,:]; e=1e-9
    if kind=="disc": c,r=x*x+y*y<(L/2)**2,x*x+y*y<(l/2)**2
    elif kind=="plane": c,r=(abs(x)<L/2-e),(abs(x)<l/2-e)
    else: c,r=(abs(x)<L/2-e)&(abs(y)<W/2-e),(abs(x)<l/2-e)&(abs(y)<w/2-e)
    a[c&(z>0)&(z<H)]=1; a[r&(z>=H)&(z<H+h)]=3; return a
def frame(q,sp,off,ms,plane):
    """Cells around the metal with ms sand cells on each side; off = position of a grid plane."""
    L,W,H,l,w,h=[v*E for v in q]; lo=[-max(L,l)/2,-max(W,w)/2,0.]; hi=[max(L,l)/2,max(W,w)/2,H+h]; org,n=[],[]
    for a in range(3):
        if plane and a==1: org.append(-sp[a]/2); n.append(1); continue
        i=math.floor((lo[a]-off[a])/sp[a]+1e-9)-ms; j=math.ceil((hi[a]-off[a])/sp[a]-1e-9)+ms; org.append(off[a]+i*sp[a]); n.append(j-i)
    return org,n
def auto(kind,q):
    L,W,H=[v*E for v in q[:3]]
    if kind=="plane": W=10*max(L,H)
    m=T0.cylinder(L/2,H,96).mesh if kind=="disc" else SurfaceMesh.from_arrays(*(lambda b:(b.vertices,b.faces))(T0.boxes_union_mesh([((-L/2,-W/2,0.),(L/2,W/2,H))])),merge_vertices=False)
    g=generate_voxel_grid(m).grid; sp=list(g.spacing_m); b=np.asarray(m.vertices_m); off=[float(b[:,a].min()) for a in range(3)]
    if kind=="disc": off[2]=0.
    return sp,off
def fit(kind,q,sp0):
    """Spacing and position per axis that fit casting and riser: smallest sum of the largest size errors, cell size (volume) within 5 % of the automatic one."""
    L,W,H,l,w,h=[v*E for v in q]; fac=np.linspace(.87,1.15,57); best=[]
    axes=[("xy",None)] if kind=="disc" else [(0,((-L/2,L/2),(-l/2,l/2)))]+([] if kind=="plane" else [(1,((-W/2,W/2),(-w/2,w/2)))])
    for a,seg in axes+[(2,((0,H),(H,H+h)))]:
        c=[]
        for f in fac:
            s=sp0[0 if a=="xy" else a]*f; top=(1e9,)
            for o in np.arange(0,1,.05):
                if a=="xy":
                    x=(np.arange(-40,41)+.5+o)*s; r2=x[:,None]**2+x[None,:]**2; err=[abs((r2<(D/2)**2).sum()*s*s/(math.pi*D*D/4)-1) for D in (L,l)]
                else: x=(np.arange(-60,61)+.5+o)*s; err=[abs(((x>p)&(x<r)).sum()*s/(r-p)-1) for p,r in seg]
                top=min(top,(round(max(err),6),round(sum(err),6),o*s))
            c.append((top[0],f,top[2]))
        best.append(c)
    pw=[2 if a=="xy" else 1 for a,_ in axes]+[1]; pick=(1e9,)
    for combo in itertools.product(*best):
        v=math.prod(c[1]**p for c,p in zip(combo,pw))
        if .95<=v<=1.05: pick=min(pick,(round(sum(c[0] for c in combo),6),round(abs(v-1),6),combo))
    c=pick[2]; full=[c[0],c[0],c[1]] if kind=="disc" else [c[0],(0,1,0),c[1]] if kind=="plane" else list(c)
    return [s*k[1] for s,k in zip(sp0,full)],[k[2] for k in full]
def reference(kind,q,c,sp,f,ms):
    """disc: r-z model; plane: half model; box: quarter model. Cells of f units, which every wall fits; the grids have 3.1 to 4.4 units per cell."""
    d=float(f)
    n=lambda v:round(v/d); m=math.ceil(ms*max(sp)/E/d); L,W,H,l,w,h=q; nx=max(n(L/2),n(l/2))+m; ny=1 if kind!="box" else max(n(W/2),n(w/2))+m
    a=np.full((nx,ny,n(H)+n(h)+2*m),2); a[:n(L/2),:ny if kind!="box" else n(W/2),m:m+n(H)]=1; a[:n(l/2),:ny if kind!="box" else n(w/2),m+n(H):m+n(H)+n(h)]=3; g=None
    if kind=="disc":
        k=np.arange(a.size).reshape(a.shape); r=np.broadcast_to((np.arange(nx)+.5)[:,None,None],a.shape); one=lambda v:np.ones(v.size)
        X=[k[:-1].ravel(),k[1:].ravel(),np.broadcast_to(np.arange(1.,nx)[:,None,None],(nx-1,)+a.shape[1:]).ravel()]; Z=[k[:,:,:-1].ravel(),k[:,:,1:].ravel(),r[:,:,:-1].ravel()]
        g=Graph(r.ravel().copy(),[X+[one(X[0])]*2,[k[:0].ravel(),k[:0].ravel(),np.ones(0),np.ones(0),np.ones(0)],Z+[one(Z[0])]*2])
    return run_sp(a,(d*E,)*3,c,g),d,a.size
mar=lambda t:100*(t[1]-t[0])/max(t)
def true_volume(kind,q):
    L,W,H,l,w,h=[v*E for v in q]; A=lambda a,b:math.pi*a*a/4 if kind=="disc" else a if kind=="plane" else a*b
    return A(L,W)*H,A(l,w)*h
def go(kind,part,parts,seed):
    global E
    out=f"order_{kind}_{part}_{parts}.jsonl"; done={json.loads(l)["i"] for l in open(out)} if os.path.exists(out) else set(); rng=np.random.default_rng(seed+len(kind)*7)
    for i,c in draw(seed+len(kind),NUM[kind]):
        k=4 if kind=="box" else 2; m=2 if kind=="box" else 1; I=lambda a,b,k:k*int(rng.integers(math.ceil(a/k),b//k+1)); H=I(20,28,m); L=I(2*H,4*H,k); W=I(2*H,4*H,k); l=I(.8*H,min(L,2*H),k); w=I(.8*H,min(W,2*H),k); h=I(l,2*l,m); q=(L,W,H,l,w,h); E=lu3(rng)
        if i%parts!=part or i in done: continue
        t0=time.time(); sp,off=auto(kind,q); rec=dict(i=i,q=q,u=E,sp=sp); dz=min(sp); ms=6
        if kind!="plane":   # the plane section freezes later than the body, so it tells cheaply that the sand would be too thick
            org,n=frame(q,sp,off,12,True); t_=max(run_sp(ids_of("plane",q,sp,org,n),sp,c,end=(18/3.5*dz)**2/alpha(c)))
            if not math.ceil(3.5*math.sqrt(alpha(c)*(t_ if t_>0 else 1e12))/dz)+1<=18: open(out,"a").write(json.dumps(dict(rec,skipped="sand 2D"))+"\n"); continue
        while True:
            org,n=frame(q,sp,off,ms,kind=="plane"); a=ids_of(kind,q,sp,org,n); s=run_sp(a,sp,c,end=(12/3.5*dz)**2/alpha(c)); solid=all(v>0 for v in s); need=math.ceil(3.5*math.sqrt(alpha(c)*max(s))/dz)+1 if solid else 99
            if not solid and ms<12: ms=12; continue
            if ms>=need or need>12: break
            ms=need
        if need>12: rec["skipped"]="sand"
        else:
            sp2,off2=fit(kind,q,sp); org2,n2=frame(q,sp2,off2,ms,kind=="plane"); a2=ids_of(kind,q,sp2,org2,n2); s2=run_sp(a2,sp2,c); rough=.5*(mar(s)+mar(s2)); p=[1.,0.]
            if abs(rough)<=25: p,_,_=reference(kind,q,c,sp,2 if kind=="box" else 1,ms)
            if abs(mar(p))>NEAR: rec.update(skipped="far",pilot=mar(p),rough=rough)
            else:
                b,d,cells=reference(kind,q,c,sp,1,ms) if kind=="box" else (p,_,_); tv=true_volume(kind,q); cv=lambda a,sp:[100*((a==k).sum()*(sp[0]*sp[2] if kind=="plane" else math.prod(sp))/v-1) for k,v in zip((1,3),tv)]
                rec.update(ms=ms,ref=b,pilot=mar(p),s=s,vol=cv(a,sp),fit=s2,vol_fit=cv(a2,sp2),sp_fit=sp2,off_fit=off2,cells=[a.size,a2.size],h=c["h"])
                if kind=="disc":   # given grids: 2 to 6 voxels across the thinnest size, two positions each
                    r2=np.random.default_rng((seed,i)); t=min(q[0],q[2],q[3],q[5])*E; rec["given"]=[]
                    for k in (2,3,4,5,6):
                        for _ in range(2):
                            e=t/k; o3=[float(v)*e for v in r2.uniform(0,1,3)]; m3=math.ceil(ms*max(sp)/e-1e-9); og,ng=frame(q,(e,)*3,o3,m3,False); a3=ids_of(kind,q,(e,)*3,og,ng); rec["given"].append(dict(k=k,off=o3,run=run_sp(a3,(e,)*3,c),vol=cv(a3,(e,)*3)))
        rec["sec"]=round(time.time()-t0,1); open(out,"a").write(json.dumps(rec)+"\n"); print(i,rec.get("skipped") or "%.1f %.1f %.1f"%(mar(rec["ref"]),mar(rec["s"]),mar(rec["fit"])),rec["sec"],flush=True)
if __name__=="__main__": go(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]) if len(sys.argv)>4 else 2512)
