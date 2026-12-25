"""Study #2480, fresh cases (seed 4801, never used before): blocks along the grid and turned on it, and round bodies.
usage: fresh.py blocks|round PART PARTS"""
import sys
from variants import *
from solid_convergence_study import radial
SEED=4801; NB,NR=40,40
def draw(seed,n):
    a4.SEED["fresh"],a4.NUM["fresh"]=seed,n; return materials("fresh")
def turned(q,ms,deg,shift):
    """The whole casting with riser, mirrored to its full width, turned by deg and shifted; centers decide."""
    cw,ch,nw,nh,rw,rh=[v/4 for v in q]; H=ch+nh+rh; W=max(cw,rw); t=math.radians(deg); c,s=math.cos(t),math.sin(t)
    P=np.array([(x,y) for x in (-W,W) for y in (0,H)]); Q=P@np.array([[c,s],[-s,c]]); lo=Q.min(0); n=np.ceil(Q.max(0)-lo).astype(int)+1+2*ms
    X,Y=np.meshgrid(np.arange(n[0])+.5,np.arange(n[1])+.5,indexing="ij"); X=X+lo[0]-ms-shift[0]; Y=Y+lo[1]-ms-shift[1]
    x=abs(c*X+s*Y); y=-s*X+c*Y; a=np.full(X.shape,2)
    a[(x<cw)&(y>0)&(y<ch)]=1; a[(x<nw)&(y>=ch)&(y<ch+nh)]=3; a[(x<rw)&(y>=ch+nh)&(y<H)]=3
    return a
def by_pair(ids,vol_true,len_true):
    links=grid_links(ids); f=ids.ravel(); vol=np.ones(f.size)
    for b,v in vol_true.items(): vol[f==b]=v/(f==b).sum()
    for p,t in len_true.items():
        ms_=[((np.minimum(f[l[0]],f[l[1]])==p[0])&(np.maximum(f[l[0]],f[l[1]])==p[1])) for l in links]; v=sum(m.sum() for m in ms_)
        for l,m in zip(links,ms_):
            if v: l[2][m]=t/v
    return Graph(vol,links)
def run_full(ids,c,g):   # like run(), but no symmetry plane is needed: X_MIN is far away in sand
    return run(ids[:,:,None],c,g)[0]
def blocks(part,parts):
    out=f"fresh_blocks_{part}_{parts}.jsonl"; done={json.loads(l)["i"] for l in open(out)} if os.path.exists(out) else set(); rng=np.random.default_rng(99)
    for i,c in draw(SEED,NB*3):
        turns=[(float(rng.uniform(5,40)),tuple(rng.uniform(0,1,2))) for _ in range(3)]
        if i%parts!=part or i in done: continue
        t0=time.time(); g=c["g"]; ms=8; amax=max(c["sand"].conductivity_w_per_m_k)/min(c["sand"].specific_heat_j_per_kg_k)/c["sand"].density_kg_per_m3
        while True:
            s=[run(a4.ids(g,ms,1,o),c,None)[0] for o in range(4)]; need=math.ceil(4.5*math.sqrt(amax*max(map(max,s)))/c["dx"])+1
            if ms>=need or need>16: break
            ms=need
        if need>16: open(out,"a").write(json.dumps(dict(i=i,skipped=need))+"\n"); continue
        rec=dict(i=i,g=g,ms=ms,s=s,b=a4.solve(g,ms,4,0,c["dx"],c["metal"],c["sand"],c["h"],c["pour"])[:2])
        for v in ("v3","v4"): rec[v]=[run(a4.ids(g,ms,1,o),c,VARIANTS[v](a4.ids(g,ms,1,o)[:,:,0],g,o,ms))[0] for o in range(4)]
        tv,tw=body(g,0,ms); tv={k:2*v for k,v in tv.items()}; tl={p:2*sum(w.get(p,0) for w in tw) for p in ((1,2),(2,3),(1,3))}
        rec["turns"]=turns; rec["ts"],rec["tv3"]=[],[]
        for deg,sh in turns:
            a=turned(g,ms,deg,sh); rec["ts"].append(run_full(a,c,None)); rec["tv3"].append(run_full(a,c,by_pair(a,tv,tl)))
        rec["sec"]=round(time.time()-t0,1); open(out,"a").write(json.dumps(rec)+"\n"); print(i,rec["sec"],flush=True)
def round_(part,parts):
    out=f"fresh_round_{part}_{parts}.jsonl"; rng=np.random.default_rng(77)
    for i,c in draw(SEED+1,NR):
        R=float(np.exp(rng.uniform(math.log(1.2),math.log(8)))); shifts=[tuple(rng.uniform(0,1,2)) for _ in range(4)]
        if i%parts!=part: continue
        dx=c["dx"]; ms=12; t0=time.time()
        while True:
            case=radial.RadialCase(shape="cylinder",metal_half_width_m=R*dx,mold_thickness_m=ms*dx,contact_w_per_m2_k=min(c["h"],st.PERFECT_CONTACT_W_PER_M2_K),pour_temperature_k=c["pour"],mold_temperature_k=300.)
            try:
                sol=radial.solve(case,c["metal"],c["sand"],radial.graded_edges_m(R*dx,0.,80,st.REFERENCE_GRADING)[::-1],radial.graded_edges_m(R*dx,(R+ms)*dx,160,st.REFERENCE_GRADING),end_time_s=1e7).solidification_time_s
            except ValueError as e:   # too little sand to freeze the metal
                assert 'not solid' in str(e); ms=math.ceil(1.5*ms)
                if ms>40: break
                continue
            a_=max(c["sand"].conductivity_w_per_m_k)/min(c["sand"].specific_heat_j_per_kg_k)/c["sand"].density_kg_per_m3; need=math.ceil(4.5*math.sqrt(a_*sol*1.5)/dx)+1
            if ms>=need: break
            ms=need
        if ms>40: open(out,"a").write(json.dumps(dict(i=i,skipped=ms))+"\n"); continue
        rec=dict(i=i,R=R,ms=ms,h=c["h"],b=sol,s=[],v2=[],v3=[]); n=2*math.ceil(R)+1+2*ms
        for sh in shifts:
            x=np.arange(n)+.5-n/2-sh[0]+.5; y=np.arange(n)+.5-n/2-sh[1]+.5; a=np.where(x[:,None]**2+y[None,:]**2<R*R,1,2); a[0,0]=3   # one lone riser cell in the far corner keeps the table complete
            for k,g in (("s",None),("v2",by_pair(a,{1:math.pi*R*R},{})),("v3",by_pair(a,{1:math.pi*R*R},{(1,2):2*math.pi*R}))): rec[k].append(run_full(a,c,g)[0])
        rec["sec"]=round(time.time()-t0,1); open(out,"a").write(json.dumps(rec)+"\n"); print("round",i,rec["sec"],flush=True)
if __name__=="__main__": {"blocks":blocks,"round":round_}[sys.argv[1]](int(sys.argv[2]),int(sys.argv[3]))
