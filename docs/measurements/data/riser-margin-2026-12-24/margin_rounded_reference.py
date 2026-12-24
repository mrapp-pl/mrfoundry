"""Times per region: a block casting, a neck and a riser on top of it (2D, half, symmetric about x=0), sand around.
usage: margin_rounded_reference.py SET PART PARTS"""
import sys,math,time,json,os,numpy as np
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[4]/"tools"))
import solid_convergence_study as st
from solid_convergence_study import radial
from mrfoundry.mesh import MaterialCategory,MaterialDomain,DEFAULT_ALIGNMENT
from mrfoundry.mesh.material_domain import MaterialTable,MaterialEntry
from mrfoundry.solid import Side,SymmetryPlane,NativeUpdateStep
SEED={"off":3101,"offnew":3202}; NUM={"off":60,"offnew":80}
def lu(rng,a,b): return float(np.exp(rng.uniform(math.log(a),math.log(b))))
T_=MaterialTable((MaterialEntry(1,"fictitious_alloy",MaterialCategory.CASTING),MaterialEntry(2,"fictitious_sand",MaterialCategory.SAND),MaterialEntry(3,"fictitious_alloy",MaterialCategory.RISER)))
def paint(X,Y,q,y0):   # q in quarter voxels; X, Y centers in quarter voxels
    cw,ch,nw,nh,rw,rh=q; a=np.full((len(X),len(Y)),2); x=X[:,None]; y=Y[None,:]-y0
    a[(x<cw)&(y>0)&(y<ch)]=1; a[(x<nw)&(y>ch)&(y<ch+nh)]=3; a[(x<rw)&(y>ch+nh)&(y<ch+nh+rh)]=3
    return a[:,:,None]
def ids(q,ms,f,off):    # f=1: voxels, moved by off quarters; f=4: exact
    n=[math.ceil(max(q[0],q[4])/4)+ms, math.ceil((q[1]+q[3]+q[5])/4)+1+2*ms]
    c=lambda m: (np.arange(m*f)+.5)*4/f-1e-3
    return paint(c(n[0]),c(n[1]),q,4*ms+(off if f==1 else 0))
def solve(q,ms,f,off,dx,metal,sand,h,pour,end=1e7,mask=None):
    st.POUR_K=pour; a=(ids(q,ms,f,off) if mask is None else np.repeat(np.repeat(mask,f,0),f,1)).astype(np.uint8)
    d=MaterialDomain(a,(0.,0.,0.),(dx/f,)*3,T_,DEFAULT_ALIGNMENT)
    r=st.simulate_solidification(d,st.solver_materials(metal,sand,h),initial=st.InstantFill(pour_temperature_k=pour,mold_temperature_k=300.),settings=st.RunSettings(end,stop_when_solid=True),update_step=NativeUpdateStep,outer=st.OuterConditions({s:st.Adiabatic() for s in Side}|{Side.X_MIN:SymmetryPlane()}))
    t=r.solidification_time_s
    if np.isnan(t[a!=2]).any(): return math.nan,math.nan,0,0
    return float(t[a==1].max()),float(t[a==3].max()),int((a==1).sum()),int((a==3).sum())
if __name__=="__main__":
    which,part,parts=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
    rng=np.random.default_rng(SEED[which]); f_=f"reg_{which}.jsonl"
    src={}
    for l in open(f_): r=json.loads(l); src.setdefault(r["i"],r)
    f_=f"reg_{which}_rounded.jsonl"; done={json.loads(l)["i"] for l in open(f_)} if os.path.exists(f_) else set()
    for i in range(NUM[which]):
        pour=rng.uniform(950,1850); fr=rng.uniform(10,250); sup=rng.uniform(20,150); liq=pour-sup; sol=liq-fr
        metal=radial.Medium(density_kg_per_m3=lu(rng,2500,8000),temperature_k=(300.,sol,liq,pour),specific_heat_j_per_kg_k=tuple(lu(rng,450,1100) for _ in range(4)),conductivity_w_per_m_k=tuple(lu(rng,15,180) for _ in range(4)),latent_heat_j_per_kg=lu(rng,150e3,450e3),solidus_k=sol,liquidus_k=liq)
        kb=lu(rng,.4,1.5); k=(kb*rng.uniform(.8,1.3),kb,kb*rng.uniform(.8,1.3)); c=tuple(lu(rng,800,1300) for _ in range(3))
        sand=radial.Medium(density_kg_per_m3=lu(rng,1300,2800),temperature_k=(300.,.5*(300+pour),pour),specific_heat_j_per_kg_k=c,conductivity_w_per_m_k=k)
        I=lambda a,b: int(rng.integers(4*a,4*b+1))
        ch=I(2,8); cw=I(1,8); rw=I(1,5); rh=I(2,10); nh=I(1,2) if rng.random()<.67 else 0; nw=int(rng.integers(4,min(cw,rw)+1)) if nh else rw
        g=(cw,ch,nw,nh,rw,rh); dx=lu(rng,.002,.015); h=lu(rng,300,5000) if rng.random()<.75 else math.inf
        if i%parts!=part or i in done or i not in src or "s" not in src[i]: continue
        r=src[i]; assert tuple(r["g"])==g and abs(r["dx"]-dx)<1e-12
        t0=time.time(); print(i,flush=True); ms=r["ms"]; M=[ids(g,ms,1,o) for o in range(4)]; seen={}; q=[]
        for m in M:
            key=m.tobytes()
            if key not in seen: seen[key]=solve(g,ms,4,0,dx,metal,sand,h,pour,mask=m)
            q.append(seen[key])
        open(f_,"a").write(json.dumps(dict(i=i,q=q,n=len(seen),sec=round(time.time()-t0,1)))+"\n")
