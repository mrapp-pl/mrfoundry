"""Prototype 2: the program picks the box of the short steps from the step limits of the cells.

The box holds all metal and every cell whose own limit is below the long step. Outer faces,
several bodies and any materials are allowed.
"""
import time
from dataclasses import replace
import numpy as np
from mrfoundry.solid import NativeUpdateStep
from mrfoundry.solid.conduction import AXES,lower_cells,upper_cells,OuterFaces
from mrfoundry.solid.update_step import ThermalState
def own_limits(p):
    lo,hi=p.temperature_range_k
    cap=p.per_cell(lambda n,_:p.enthalpy_tables[n].minimum_heat_capacity_j_per_m3_k(lo,hi)); k=p.per_cell(lambda n,_:p.conductivity_tables[n].maximum_w_per_m_k(lo,hi))
    tot=np.zeros(p.shape)
    for ax in AXES:
        g=p.inner_conductances_w_per_k(k,ax,p.contact_resistances_m2_k_per_w(ax)); tot[lower_cells(ax)]+=g; tot[upper_cells(ax)]+=g
    f=tot.reshape(-1)
    for faces,g in zip(p.outer_faces,p.outer_conductances_w_per_k(k)): f[faces.cells]+=g
    with np.errstate(divide="ignore",invalid="ignore"): return np.where((tot>0)&(p.material_ids!=0),p.cell_volume_m3*cap/tot,np.inf)
class Sub2:
    name="lts prototype 2"; last=None
    def __init__(s,problem,metal=(1,2),factor=.5,slow_factor=None,margin=1,max_m=1000,force_m=None,share=None):
        s.p=problem; ids=np.asarray(problem.material_ids); s.ids=ids; L=own_limits(problem); fast=np.isin(ids,metal)
        slow_factor=factor if slow_factor is None else slow_factor
        dt=factor*L.min(); s.dt=dt
        # the most frequent slow material sets the long step; faster cells join the box
        bulk=int(np.bincount(ids[~fast&(ids!=0)]).argmax()); q=(ids==bulk)&~fast
        w0=np.argwhere(fast); far=np.ones(ids.shape,bool); far[tuple(slice(max(u-margin,0),v+1+margin) for u,v in zip(w0.min(0),w0.max(0)))]=False
        cand=L[q&far].min() if (q&far).any() else dt; m=int(min(max_m,max(1,np.floor(slow_factor*cand/dt+1e-9))))
        if force_m: m=force_m
        s.share=share; s.now=0.; s.most=m; s.long_steps=0
        fast|=(L<m*dt/slow_factor*(1-1e-9))&(ids!=0)&(force_m is None); s.m=m
        w=np.argwhere(fast); lo=np.maximum(w.min(0)-margin,0); hi=np.minimum(w.max(0)+1+margin,ids.shape)
        out=np.ones(ids.shape,bool); s.box=tuple(slice(a,b) for a,b in zip(lo,hi)); out[s.box]=False
        s.slow_factor=m*dt/float(L[out&(ids!=0)].min()) if (out&(ids!=0)).any() else 0.
        s.box_share=float(np.prod(hi-lo)/ids.size)
        g=[(max(a-1,0),min(b+1,n)) for a,b,n in zip(lo,hi,ids.shape)]
        s.crop=tuple(slice(a,b) for a,b in g); s.iic=tuple(slice(a-c[0],b-c[0]) for a,b,c in zip(lo,hi,g))
        cid=np.ascontiguousarray(ids[s.crop]).copy(); gm=np.ones(cid.shape,bool); gm[s.iic]=False; s.ghost=gm
        cnt=sum((~((np.arange(n)>=q.start)&(np.arange(n)<q.stop))).astype(int).reshape([-1 if i==ax else 1 for i in range(3)]) for ax,(n,q) in enumerate(zip(cid.shape,s.iic)))
        cid[cnt>1]=0; s.cid=cid
        inn,ot=[],[]
        for F in problem.outer_faces:
            xyz=np.array(np.unravel_index(F.cells,ids.shape)); i=np.all([(xyz[a]>=lo[a])&(xyz[a]<hi[a]) for a in range(3)],axis=0)
            if i.any(): inn.append(replace(F,cells=np.sort(np.ravel_multi_index(tuple(xyz[a][i]-g[a][0] for a in range(3)),cid.shape))))
            if (~i).any(): ot.append(replace(F,cells=F.cells[~i]))
        s.inner=NativeUpdateStep(replace(problem,material_ids=cid,outer_faces=tuple(inn)))
        oid=ids.copy(); oid[s.box]=0; s.has_outer=bool(oid.any())
        s.outer=NativeUpdateStep(replace(problem,material_ids=oid,outer_faces=tuple(ot)))
        s.a,s.b=ThermalState.empty(cid.shape),ThermalState.empty(cid.shape); s.faces=[]
        for ax in range(3):
            for side in (0,1):
                q=s.box[ax]
                if (side==0 and q.start==0) or (side==1 and q.stop==ids.shape[ax]): continue
                i_in=(s.iic[ax].start if side==0 else s.iic[ax].stop-1); i_gh=i_in-1 if side==0 else i_in+1
                sel=lambda i:tuple(i if a==ax else s.iic[a] for a in range(3))
                full=tuple((q.start-1 if side==0 else q.stop) if a==ax else s.box[a] for a in range(3))
                A,B=cid[sel(i_in)],cid[sel(i_gh)]
                s.faces.append((sel(i_in),sel(i_gh),full,A,B,np.asarray(problem.contact_resistance_m2_k_per_w)[A,B],problem.spacing_m[ax]/2,problem.face_area_m2(ax),np.zeros(A.shape)))
        s.k=0; s.since=0.; s.t=dict(inner=0.,outer=0.,flux=0.,copy=0.); s.pending_j=0.; s.tmin,s.tmax=np.inf,-np.inf; Sub2.last=s
    def _k(s,ids,T):
        out=np.ones(T.shape)
        for n,t in s.p.conductivity_tables.items():
            q=ids==n
            if q.any(): out[q]=t.at(T[q])
        return out
    def advance(s,old,new,dt):
        T=time.perf_counter; t0=T()
        if s.k==0:
            if s.share: s.m=int(min(s.most,max(1,np.floor(s.share*s.now/s.dt))))
            s.long_steps+=1
            new.enthalpy_j_per_m3[...]=old.enthalpy_j_per_m3; new.temperature_k[...]=old.temperature_k
            s.a.enthalpy_j_per_m3[...]=old.enthalpy_j_per_m3[s.crop]; s.a.temperature_k[...]=old.temperature_k[s.crop]
            s.gh,s.gt=s.a.enthalpy_j_per_m3[s.ghost],s.a.temperature_k[s.ghost]
        t1=T(); a,b=s.a,s.b; heat=s.inner.advance(a,b,dt); t2=T()
        for i,g,full,A,B,R,half,area,acc in s.faces:
            Ti,Tg=a.temperature_k[i],a.temperature_k[g]; acc+=dt*area/(half/s._k(A,Ti)+R+half/s._k(B,Tg))*(Ti-Tg)
        t3=T(); b.enthalpy_j_per_m3[s.ghost]=s.gh; b.temperature_k[s.ghost]=s.gt
        s.a,s.b=b,a; s.k+=1; s.since+=dt; s.now+=dt; t4=T(); t5=t4
        if s.k==s.m:
            if s.has_outer:
                heat+=s.outer.advance(old,new,s.since)
            t5=T(); V=s.p.cell_volume_m3
            for i,g,full,A,B,R,half,area,acc in s.faces:
                h=new.enthalpy_j_per_m3[full]+acc/V; new.enthalpy_j_per_m3[full]=h; tt=new.temperature_k[full]
                for n,tab in s.p.enthalpy_tables.items():
                    q=B==n
                    if q.any(): tt[q]=tab.temperature_k(h[q])
                new.temperature_k[full]=tt; acc[...]=0.
            s.k=0; s.since=0.
        new.enthalpy_j_per_m3[s.box]=b.enthalpy_j_per_m3[s.iic]; new.temperature_k[s.box]=b.temperature_k[s.iic]
        if s.k==0:
            v=new.temperature_k[s.ids!=0]; s.tmin=min(s.tmin,float(v.min())); s.tmax=max(s.tmax,float(v.max()))
        s.pending_j=sum(float(f[-1].sum()) for f in s.faces); t6=T()
        s.t["copy"]+=t1-t0+t4-t3+t6-t5; s.t["inner"]+=t2-t1; s.t["flux"]+=t3-t2; s.t["outer"]+=t5-t4
        return heat
