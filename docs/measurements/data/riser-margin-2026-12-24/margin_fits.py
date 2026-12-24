"""Times per region: a block casting, a neck and a riser on top of it (2D, half, symmetric about x=0), sand around.
usage: margin_fits.py SET PART PARTS"""
import sys,math,time,json,os,numpy as np
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[4]/"tools"))
import solid_convergence_study as st
from solid_convergence_study import radial
from mrfoundry.mesh import MaterialCategory,MaterialDomain,DEFAULT_ALIGNMENT
from mrfoundry.mesh.material_domain import MaterialTable,MaterialEntry
from mrfoundry.solid import Side,SymmetryPlane,NativeUpdateStep
SEED={"cal":2101,"new":2202}; NUM={"cal":60,"new":60}
def lu(rng,a,b): return float(np.exp(rng.uniform(math.log(a),math.log(b))))
T_=MaterialTable((MaterialEntry(1,"fictitious_alloy",MaterialCategory.CASTING),MaterialEntry(2,"fictitious_sand",MaterialCategory.SAND),MaterialEntry(3,"fictitious_alloy",MaterialCategory.RISER)))
def ids(g,ms,f):
    cw,ch,nw,nh,rw,rh=[v*f for v in g]; s=ms*f
    a=np.full((max(cw,rw)+s,ch+nh+rh+2*s),2)
    a[:cw,s:s+ch]=1; a[:nw,s+ch:s+ch+nh]=3; a[:rw,s+ch+nh:s+ch+nh+rh]=3
    return a[:,:,None]
def solve(g,ms,f,dx,metal,sand,h,pour,end=1e7):
    st.POUR_K=pour; a=ids(g,ms,f).astype(np.uint8)
    d=MaterialDomain(a,(0.,0.,0.),(dx/f,)*3,T_,DEFAULT_ALIGNMENT)
    r=st.simulate_solidification(d,st.solver_materials(metal,sand,h),initial=st.InstantFill(pour_temperature_k=pour,mold_temperature_k=300.),settings=st.RunSettings(end,stop_when_solid=True),update_step=NativeUpdateStep,outer=st.OuterConditions({s:st.Adiabatic() for s in Side}|{Side.X_MIN:SymmetryPlane()}))
    t=r.solidification_time_s
    s=ms*f; cw,ch,nw,nh,rw,rh=[v*f for v in g]
    c=t[:cw,s:s+ch,0]; i=np.unravel_index(np.argmax(c),c.shape)
    # last casting time, last riser time, where in the casting (share of the height, 1 = at the riser), time in the far lower half
    if np.isnan(t[(a==1)|(a==3)]).any(): return math.nan,math.nan,0.,0.
    return float(c.max()),float(t[a==3].max()),(i[1]+.5)/ch,float(c[:,:max(1,ch//2)].max())
if __name__=="__main__":
    which,part,parts=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
    rng=np.random.default_rng(SEED[which]); f_=f"reg_{which}.jsonl"
    done={json.loads(l)["i"] for l in open(f_)} if os.path.exists(f_) else set()
    for i in range(NUM[which]):
        pour=rng.uniform(950,1850); fr=rng.uniform(10,250); sup=rng.uniform(20,150); liq=pour-sup; sol=liq-fr
        metal=radial.Medium(density_kg_per_m3=lu(rng,2500,8000),temperature_k=(300.,sol,liq,pour),specific_heat_j_per_kg_k=tuple(lu(rng,450,1100) for _ in range(4)),conductivity_w_per_m_k=tuple(lu(rng,15,180) for _ in range(4)),latent_heat_j_per_kg=lu(rng,150e3,450e3),solidus_k=sol,liquidus_k=liq)
        kb=lu(rng,.4,1.5); k=(kb*rng.uniform(.8,1.3),kb,kb*rng.uniform(.8,1.3)); c=tuple(lu(rng,800,1300) for _ in range(3))
        sand=radial.Medium(density_kg_per_m3=lu(rng,1300,2800),temperature_k=(300.,.5*(300+pour),pour),specific_heat_j_per_kg_k=c,conductivity_w_per_m_k=k)
        ch=int(rng.integers(2,9)); cw=int(rng.integers(1,9)); rw=int(rng.integers(1,6)); rh=int(rng.integers(2,11)); nh=int(rng.integers(0,3)); nw=int(rng.integers(1,min(cw,rw)+1)) if nh else rw
        g=(cw,ch,nw,nh,rw,rh); dx=lu(rng,.002,.015); h=lu(rng,300,5000) if rng.random()<.75 else math.inf
        if i%parts!=part or i in done: continue
        t0=time.time(); print(i,flush=True); rec=dict(i=i,g=g,dx=dx,h=h,pour=pour,rho=sand.density_kg_per_m3,T=sand.temperature_k,c=c,k=k)
        try:
            ms=8; amax=max(k)/min(c)/sand.density_kg_per_m3
            for _ in range(12):
                s=solve(g,ms,1,dx,metal,sand,h,pour,end=1.2*(ms*dx/4.5)**2/amax)   # not solid by then: too little sand
                need=math.ceil(4.5*math.sqrt(amax*max(s[:2]))/dx)+1 if s[0]==s[0] and s[1]==s[1] else math.ceil(1.4*ms)
                if ms>=need: break
                ms=need
            assert ms>=need
            t1=time.time(); a=solve(g,ms,2,dx,metal,sand,h,pour); t2=time.time(); b=solve(g,ms,4,dx,metal,sand,h,pour)
            rec|=dict(ms=ms,s=s,a=a,b=b,t=[round(t1-t0,1),round(t2-t1,1)])
        except Exception as e: rec["fail"]=repr(e)[:300]
        rec["sec"]=round(time.time()-t0,1); open(f_,"a").write(json.dumps(rec)+"\n")
