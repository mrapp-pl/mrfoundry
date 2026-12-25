"""Study #2480: variant v3r (true volume; the area factor acts only on the contact resistance), 3D blocks.
usage: extra.py old|blocks|round|3d PART PARTS"""
import glob
from fresh import *
class StepR(Step):
    """The area factor of a face divides the contact resistance and leaves the half cells alone."""
    def __init__(s,p,g):
        s.g=g; super().__init__(p,g)
    def cond(s,k):
        f=np.concatenate([l[2] for l in s.g.links]); return (s.a/f)/(s.di/k[s.i]+s.r/f+s.dj/k[s.j])
def links3(ids):
    n=np.arange(ids.size).reshape(ids.shape); out=[]
    for ax in range(3):
        lo=np.take(n,range(ids.shape[ax]-1),ax).ravel(); hi=np.take(n,range(1,ids.shape[ax]),ax).ravel(); o=np.ones(lo.size); out.append([lo,hi,o.copy(),o,o])
    return out
def pairs3(ids,vol_true,len_true):
    links=links3(ids); f=ids.ravel(); vol=np.ones(f.size)
    for b,v in vol_true.items(): vol[f==b]=v/(f==b).sum()
    for p,t in len_true.items():
        M=[((np.minimum(f[l[0]],f[l[1]])==p[0])&(np.maximum(f[l[0]],f[l[1]])==p[1])) for l in links]; v=sum(m.sum() for m in M)
        for l,m in zip(links,M):
            if v: l[2][m]=t/v
    return Graph(vol,links)
def run3(ids3,c,g,cls=Step,sym=(Side.X_MIN,)):
    st.POUR_K=c["pour"]; d=MaterialDomain(ids3.astype(np.uint8),(0.,0.,0.),(c["dx"]*c.get("scale",1.),)*3,a4.T_,DEFAULT_ALIGNMENT); box={}
    def factory(p): box["s"]=NativeUpdateStep(p) if g is None else cls(p,g); return box["s"]
    kw=dict(initial=st.InstantFill(pour_temperature_k=c["pour"],mold_temperature_k=300.),outer=st.OuterConditions({s:st.Adiabatic() for s in Side}|{s:SymmetryPlane() for s in sym})); mats=st.solver_materials(c["metal"],c["sand"],c["h"]); dt=None
    if g is not None: st.simulate_solidification(d,mats,settings=st.RunSettings(1e-9),update_step=factory,**kw); dt=.5*box["s"].limit
    t=st.simulate_solidification(d,mats,settings=st.RunSettings(1e7,time_step_s=dt,stop_when_solid=True),update_step=factory,**kw).solidification_time_s
    return [float(t[ids3==1].max()),float(t[ids3==3].max())]
def truth(g,ms,m=1):
    tv,tw=body(g,0,ms); return {k:m*v for k,v in tv.items()},{p:m*sum(w.get(p,0) for w in tw) for p in ((1,2),(2,3),(1,3))}
def load(pat): return {r["i"]:r for f in glob.glob(pat) for r in map(json.loads,open(f)) if "s" in r}
def box3(cw,cd,ch,rw,rd,rh,ms,f,off):   # quarter model in x and z; y is up. half widths, half depths, heights in quarter voxels
    n=[math.ceil(max(cw,rw)/4)+ms,math.ceil((ch+rh)/4)+1+2*ms,math.ceil(max(cd,rd)/4)+ms]
    x,y,z=[(np.arange(k*f)+.5)*4/f-1e-3 for k in n]; x=x[:,None,None]; y=y[None,:,None]-4*ms-(off if f==1 else 0); z=z[None,None,:]; a=np.full([k*f for k in n],2)
    a[(x<cw)&(z<cd)&(y>0)&(y<ch)]=1; a[(x<rw)&(z<rd)&(y>=ch)&(y<ch+rh)]=3; return a
def three(part,parts):
    out=f"fresh_3d_{part}_{parts}.jsonl"; done={r["i"] for p in glob.glob("fresh_3d_*.jsonl") for r in map(json.loads,open(p))}; rng=np.random.default_rng(55)
    for i,c in draw(SEED+2,60):
        I=lambda a,b:int(rng.integers(4*a,4*b+1)); q=(I(2,5),I(2,6),I(2,6),0,0,I(2,7)); q=q[:3]+(I(1,3),I(1,4))+q[5:]
        if i%parts!=part or i in done: continue
        cw,cd,ch,rw,rd,rh=q; t0=time.time(); ms=6; a_=max(c["sand"].conductivity_w_per_m_k)/min(c["sand"].specific_heat_j_per_kg_k)/c["sand"].density_kg_per_m3; sym=(Side.X_MIN,Side.Z_MIN)
        while True:
            s=[run3(box3(*q,ms,1,o),c,None,sym=sym) for o in (0,1,2,3)]; need=math.ceil(3.5*math.sqrt(a_*max(map(max,s)))/c["dx"])+1
            if ms>=need or need>9: break
            ms=need
        if need>9: open(out,"a").write(json.dumps(dict(i=i,skipped=need))+"\n"); continue
        o=min(rw,cw)*min(rd,cd); vol={1:cw*cd*ch/64,3:rw*rd*rh/64}; area={(1,2):((cw+cd)*ch+2*cw*cd-o)/16,(2,3):((rw+rd)*rh+2*rw*rd-o)/16,(1,3):o/16}
        rec=dict(i=i,g=q,ms=ms,s=s,v2=[],v3=[],v3r=[])
        for of in range(4):
            a=box3(*q,ms,1,of); G=pairs3(a,vol,area); rec["v3"].append(run3(a,c,G,sym=sym)); rec["v3r"].append(run3(a,c,G,StepR,sym)); rec["v2"].append(run3(a,c,pairs3(a,vol,{}),sym=sym))
        rec["b"]=run3(box3(*q,ms,3,0) if 0 else box3(*q,ms,4,0),dict(c,scale=.25),None,sym=sym)
        rec["sec"]=round(time.time()-t0,1); open(out,"a").write(json.dumps(rec)+"\n"); print("3d",i,rec["sec"],flush=True)
def redo(kind):
    out=f"extra_{kind}.jsonl"; done={json.loads(l)["i"] for l in open(out)} if os.path.exists(out) else set(); rng=np.random.default_rng(77)
    if kind=="round":
        src=load("fresh_round_*.jsonl")
        for i,c in draw(SEED+1,NR):
            R=float(np.exp(rng.uniform(math.log(1.2),math.log(8)))); shifts=[tuple(rng.uniform(0,1,2)) for _ in range(4)]
            if i not in src or i in done: continue
            r=src[i]; assert abs(r["R"]-R)<1e-12; v=[]
            for sh in shifts:
                n=2*math.ceil(R)+1+2*r["ms"]; x=np.arange(n)+.5-n/2-sh[0]+.5; y=np.arange(n)+.5-n/2-sh[1]+.5; a=np.where(x[:,None]**2+y[None,:]**2<R*R,1,2); a[0,0]=3
                v.append(run3(a[:,:,None],c,pairs3(a[:,:,None],{1:math.pi*R*R},{(1,2):2*math.pi*R}),StepR)[0])
            open(out,"a").write(json.dumps(dict(i=i,v3r=v))+"\n"); print(i,flush=True)
        return
    src=load("fresh_blocks_*.jsonl") if kind=="blocks" else load(str(D/"reg_off.jsonl"))
    for i,c in (draw(SEED,NB*3) if kind=="blocks" else materials()):
        if i not in src or i in done: continue
        g,ms=c["g"],src[i]["ms"]; rec=dict(i=i,v3r=[]); seen={}
        for o in range(4):
            a=a4.ids(g,ms,1,o); k=a.tobytes()
            if k not in seen: seen[k]=run3(a,c,pairs3(a,*truth(g,ms)),StepR)
            rec["v3r"].append(seen[k])
        if kind=="blocks": rec["tv3r"]=[run3(a[:,:,None],c,pairs3(a[:,:,None],*truth(g,ms,2)),StepR) for a in (turned(g,ms,d,sh) for d,sh in src[i]["turns"])]
        open(out,"a").write(json.dumps(rec)+"\n"); print(i,flush=True)
if __name__=="__main__":
    k=sys.argv[1]
    three(int(sys.argv[2]),int(sys.argv[3])) if k=="3d" else redo(k)
