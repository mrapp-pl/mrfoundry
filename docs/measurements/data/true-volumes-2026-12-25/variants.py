"""Study #2480: true volumes and contact areas of voxel bodies. Fictitious materials. 2D half model.
usage: variants.py PART PARTS   (reads reg_off.jsonl of the study/riser-margin branch)"""
import sys,json,math,time,os,itertools
from pathlib import Path
REPO=Path(__file__).resolve().parents[4]; D=Path(__file__).resolve().parents[1]/"riser-margin-2026-12-24"   # D: folder of the branch study/riser-margin
sys.path[:0]=[str(REPO/"tools"),str(D)]
import numpy as np
import solid_convergence_study as st
from solid_convergence_study import radial
import margin_does_not_fit as a4
from mrfoundry.mesh import MaterialDomain,DEFAULT_ALIGNMENT
from mrfoundry.solid import Side,SymmetryPlane,NativeUpdateStep
from mrfoundry.solid.conduction import AXES

class Graph:
    """vol: relative cell volumes; links per axis: (i, j, area factor, half width factor of i, of j)."""
    def __init__(s,vol,links): s.vol,s.links=vol,links

def grid_links(ids):
    n=np.arange(ids.size).reshape(ids.shape); out=[]
    for ax in (0,1):
        lo=n[:-1] if ax==0 else n[:,:-1]; hi=n[1:] if ax==0 else n[:,1:]
        out.append([lo.ravel(),hi.ravel(),np.ones(lo.size),np.ones(lo.size),np.ones(lo.size)])
    return out

def body(q,off,ms):
    """True volumes and wall lengths in voxels, per body and per pair and direction."""
    cw,ch,nw,nh,rw,rh=[v/4 for v in q]
    vol={1:cw*ch,3:nw*nh+rw*rh}
    low=nw if nh else rw                      # what stands on the casting
    x={(1,2):ch,(2,3):nh+rh}                  # walls across x
    y={(1,2):cw+max(cw-low,0),(2,3):rw+(abs(rw-nw) if nh else 0)+max(low-cw,0),(1,3):min(cw,low)}
    return vol,(x,y)

def voxel_walls(ids,links):
    f=ids.ravel(); out=[]
    for l in links:
        a,b=np.minimum(f[l[0]],f[l[1]]),np.maximum(f[l[0]],f[l[1]]); out.append({p:int(((a==p[0])&(b==p[1])).sum()) for p in ((1,2),(2,3),(1,3))})
    return out

def scaled(ids,q,off,ms,volume,area):
    links=grid_links(ids); f=ids.ravel(); vol=np.ones(f.size); tv,tw=body(q,off,ms); vw=voxel_walls(ids,links)
    if volume:
        for b in (1,3): vol[f==b]=tv[b]/(f==b).sum()
    if area:
        for ax,l in enumerate(links):
            a,b=np.minimum(f[l[0]],f[l[1]]),np.maximum(f[l[0]],f[l[1]])
            for p in ((1,2),(2,3),(1,3)):
                m=(a==p[0])&(b==p[1])
                if area=="pair": t=sum(w.get(p,0) for w in tw); v=sum(w[p] for w in vw)
                else: t=tw[ax].get(p,0); v=vw[ax][p]
                if v: l[2][m]=t/v
    return Graph(vol,links)

def moved(ids,q,off,ms,diagonal=True):
    """Every voxel keeps its material; the walls of the surface voxels move to where they really are."""
    nx,ny=ids.shape; cw,ch,nw,nh,rw,rh=[v/4 for v in q]; y0=ms+off/4
    X=np.repeat(np.arange(nx+1.)[:,None],ny,1); Y=np.arange(ny+1.)
    metal=ids!=2; rows=np.flatnonzero(metal.any(0)); jb,jt=rows[0],rows[-1]+1
    tops=[y0,y0+ch,y0+ch+nh,y0+ch+nh+rh]; eps=2.5e-4
    lines=[int(math.ceil(t-.5+eps-1e-9)) for t in tops]   # first row whose center lies above
    assert lines[0]==jb and lines[-1]==jt,(lines,jb,jt)
    for t,j in zip(tops,lines): Y[j]=t
    for a,b,w in ((lines[0],lines[1],cw),(lines[1],lines[2],nw),(lines[2],lines[3],rw)):
        for j in range(a,b): n=int(metal[:,j].sum()); X[n,j]=w
    assert (np.diff(Y)>.49).all() and (np.diff(X,axis=0)>.49).all()
    wx=np.diff(X,axis=0); wy=np.diff(Y); vol=(wx*wy[None,:]).ravel(); n=np.arange(nx*ny).reshape(nx,ny)
    lx=[n[:-1].ravel(),n[1:].ravel(),np.repeat(wy[None,:],nx-1,0).ravel(),wx[:-1].ravel(),wx[1:].ravel()]
    ly=[[],[],[],[],[]]
    for d in (-1,0,1):
        i=np.arange(max(0,-d),nx-max(0,d))
        for j in range(ny-1):
            ov=np.minimum(X[i+1,j],X[i+d+1,j+1])-np.maximum(X[i,j],X[i+d,j+1]); m=ov>1e-12
            t=i[m]+(0 if diagonal else 0)
            for c,v in zip(ly,(n[i[m],j],n[i[m]+d,j+1],ov[m],np.full(m.sum(),wy[j]),np.full(m.sum(),wy[j+1]))): c.append(v)
    return Graph(vol,[lx,[np.concatenate(c) for c in ly]])

class Step:
    name="study: graph step"
    def __init__(s,p,g):
        s.p=p; ids=p.material_ids.ravel(); s.n=ids.size; dx=p.spacing_m
        s.i=np.concatenate([l[0] for l in g.links]).astype(np.intp); s.j=np.concatenate([l[1] for l in g.links]).astype(np.intp)
        s.a=np.concatenate([l[2]*p.face_area_m2(ax) for ax,l in enumerate(g.links)])
        s.di=np.concatenate([l[3]*dx[ax]/2 for ax,l in enumerate(g.links)]); s.dj=np.concatenate([l[4]*dx[ax]/2 for ax,l in enumerate(g.links)])
        s.r=p.contact_resistance_m2_k_per_w[ids[s.i],ids[s.j]]; s.v=g.vol*p.cell_volume_m3; s.heat=0.
        lo,hi=p.temperature_range_k
        c=p.per_cell(lambda m,_:p.enthalpy_tables[m].minimum_heat_capacity_j_per_m3_k(lo,hi)).ravel()
        k=p.per_cell(lambda m,_:p.conductivity_tables[m].maximum_w_per_m_k(lo,hi)).ravel(); G=s.cond(k)
        s.limit=float((s.v*c/(np.bincount(s.i,G,s.n)+np.bincount(s.j,G,s.n))).min())
    def cond(s,k): return s.a/(s.di/k[s.i]+s.r+s.dj/k[s.j])
    def advance(s,old,new,dt):
        T=old.temperature_k.ravel(); q=s.cond(s.p.conductivity_w_per_m_k(old.temperature_k).ravel())*(T[s.j]-T[s.i])
        net=np.bincount(s.i,q,s.n)-np.bincount(s.j,q,s.n)
        new.enthalpy_j_per_m3[...]=old.enthalpy_j_per_m3+(dt*net/s.v).reshape(s.p.shape)
        new.temperature_k[...]=s.p.temperature_k(new.enthalpy_j_per_m3); return 0.

def materials(which="off"):
    lu=a4.lu; rng=np.random.default_rng(a4.SEED[which])
    for i in range(a4.NUM[which]):   # the same draws in the same order as margin_does_not_fit.py
        pour=rng.uniform(950,1850); fr=rng.uniform(10,250); sup=rng.uniform(20,150); liq=pour-sup; sol=liq-fr
        metal=radial.Medium(density_kg_per_m3=lu(rng,2500,8000),temperature_k=(300.,sol,liq,pour),specific_heat_j_per_kg_k=tuple(lu(rng,450,1100) for _ in range(4)),conductivity_w_per_m_k=tuple(lu(rng,15,180) for _ in range(4)),latent_heat_j_per_kg=lu(rng,150e3,450e3),solidus_k=sol,liquidus_k=liq)
        kb=lu(rng,.4,1.5); k=(kb*rng.uniform(.8,1.3),kb,kb*rng.uniform(.8,1.3)); c=tuple(lu(rng,800,1300) for _ in range(3))
        sand=radial.Medium(density_kg_per_m3=lu(rng,1300,2800),temperature_k=(300.,.5*(300+pour),pour),specific_heat_j_per_kg_k=c,conductivity_w_per_m_k=k)
        I=lambda a,b: int(rng.integers(4*a,4*b+1))
        ch=I(2,8); cw=I(1,8); rw=I(1,5); rh=I(2,10); nh=I(1,2) if rng.random()<.67 else 0; nw=int(rng.integers(4,min(cw,rw)+1)) if nh else rw
        g=(cw,ch,nw,nh,rw,rh); dx=lu(rng,.002,.015); h=lu(rng,300,5000) if rng.random()<.75 else math.inf
        yield i,dict(g=g,dx=dx,h=h,pour=pour,metal=metal,sand=sand)

def run(ids3,c,graph,limit_only=False):
    st.POUR_K=c["pour"]; d=MaterialDomain(ids3.astype(np.uint8),(0.,0.,0.),(c["dx"],)*3,a4.T_,DEFAULT_ALIGNMENT); box={}
    def factory(p):
        if graph is None: box["s"]=NativeUpdateStep(p); return box["s"]
        box["s"]=Step(p,graph); return box["s"]
    kw=dict(initial=st.InstantFill(pour_temperature_k=c["pour"],mold_temperature_k=300.),outer=st.OuterConditions({s:st.Adiabatic() for s in Side}|{Side.X_MIN:SymmetryPlane()}))
    mats=st.solver_materials(c["metal"],c["sand"],c["h"]); dt=None
    if graph is not None:
        r=st.simulate_solidification(d,mats,settings=st.RunSettings(1e-9),update_step=factory,**kw); dt=.5*box["s"].limit
    r=st.simulate_solidification(d,mats,settings=st.RunSettings(1e7,time_step_s=dt,stop_when_solid=True),update_step=factory,**kw)
    t=r.solidification_time_s; a=ids3; H=r.outputs if hasattr(r,"outputs") else None
    return [float(t[a==1].max()),float(t[a==3].max())],dt

VARIANTS={"v1":lambda *a:None,"v1g":lambda ids,q,o,ms:scaled(ids,q,o,ms,False,None),"v2":lambda ids,q,o,ms:scaled(ids,q,o,ms,True,None),
 "v3":lambda ids,q,o,ms:scaled(ids,q,o,ms,True,"pair"),"v3d":lambda ids,q,o,ms:scaled(ids,q,o,ms,True,"direction"),"v4":moved}
if __name__=="__main__":
    part,parts=int(sys.argv[1]),int(sys.argv[2]); src={}
    for l in open(D/"reg_off.jsonl"):
        r=json.loads(l)
        if "s" in r: src.setdefault(r["i"],r)
    out=f"variants_{part}_{parts}.jsonl"; done={json.loads(l)["i"] for l in open(out)} if os.path.exists(out) else set()
    cases=[(i,c) for i,c in materials() if i in src]; cases.sort(key=lambda e:src[e[0]]["sec"])
    for n,(i,c) in enumerate(cases):
        if n%parts!=part or i in done: continue
        r=src[i]; assert tuple(r["g"])==c["g"] and abs(r["dx"]-c["dx"])<1e-12
        t0=time.time(); rec=dict(i=i,b=r["b"][:2],s=[x[:2] for x in r["s"]]); seen={}
        for name in ("v1g","v2","v3","v3d","v4"):
            rec[name]=[]
            for o in range(4):
                a=a4.ids(c["g"],r["ms"],1,o); key=(name,o) if name=="v4" else (name,a.tobytes())
                if key not in seen: seen[key]=run(a,c,VARIANTS[name](a[:,:,0],c["g"],o,r["ms"]))
                rec[name].append(seen[key][0]); rec[name+"_dt"]=seen[key][1]
        rec["sec"]=round(time.time()-t0,1); open(out,"a").write(json.dumps(rec)+"\n"); print(i,rec["sec"],flush=True)
