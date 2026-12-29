"""Prototype: small steps in the box around the metal, one step M times as long in the sand.

Heat through the faces between both regions is taken from the small steps and given to the sand in
its long step, so no heat is lost. The state outside the box is only valid at the end of a long step.
"""
import time
from dataclasses import replace
import numpy as np
from mrfoundry.solid import NativeUpdateStep
from mrfoundry.solid.update_step import ThermalState
class Sub:
    name="lts prototype"
    def __init__(s,problem,threads=1,m=11,margin=1):
        s.p=problem; s.m=m; ids=np.asarray(problem.material_ids); s.ids=ids
        w=np.argwhere(ids==1); lo=np.maximum(w.min(0)-margin,0); hi=np.minimum(w.max(0)+1+margin,ids.shape)
        s.box=tuple(slice(a,b) for a,b in zip(lo,hi))
        g=[(max(a-1,0),min(b+1,n)) for a,b,n in zip(lo,hi,ids.shape)]
        s.crop=tuple(slice(a,b) for a,b in g)
        s.inner_in_crop=tuple(slice(a-c[0],b-c[0]) for a,b,c in zip(lo,hi,g))
        cid=np.ascontiguousarray(ids[s.crop]).copy()
        gm=np.ones(cid.shape,bool); gm[s.inner_in_crop]=False; s.ghost=gm
        # edges and corners of the ghost layer touch no inner cell
        cnt=sum((~((np.arange(n)>=q.start)&(np.arange(n)<q.stop))).astype(int).reshape([-1 if i==ax else 1 for i in range(3)]) for ax,(n,q) in enumerate(zip(cid.shape,s.inner_in_crop)))
        cid[cnt>1]=0
        assert not problem.outer_faces
        s.inner=NativeUpdateStep(replace(problem,material_ids=cid),threads=threads)
        oid=ids.copy(); oid[s.box]=0
        s.outer=NativeUpdateStep(replace(problem,material_ids=oid),threads=threads); s.oid=oid
        s.a,s.b=ThermalState.empty(cid.shape),ThermalState.empty(cid.shape); s.cid=cid
        s.faces=[]
        for ax in range(3):
            for side in (0,1):
                q=s.box[ax]
                if (side==0 and q.start==0) or (side==1 and q.stop==ids.shape[ax]): continue
                i_in=(s.inner_in_crop[ax].start if side==0 else s.inner_in_crop[ax].stop-1); i_gh=i_in-1 if side==0 else i_in+1
                sel=lambda i:tuple(i if a==ax else s.inner_in_crop[a] for a in range(3))
                full=tuple((q.start-1 if side==0 else q.stop) if a==ax else s.box[a] for a in range(3))
                A,B=cid[sel(i_in)],cid[sel(i_gh)]
                R=np.asarray(problem.contact_resistance_m2_k_per_w)[A,B]
                s.faces.append((sel(i_in),sel(i_gh),full,A,B,R,problem.spacing_m[ax]/2,problem.face_area_m2(ax),np.zeros(A.shape)))
        s.k=0; s.since=0.; s.t=dict(inner=0.,outer=0.,flux=0.,copy=0.); s.pending_j=0.; s.stale=False
        Sub.last=s
    def _k(s,ids,T):
        out=np.empty(T.shape)
        for n,t in s.p.conductivity_tables.items():
            q=ids==n
            if q.all(): return t.at(T)
            if q.any(): out[q]=t.at(T[q])
        return out
    def advance(s,old,new,dt):
        T=time.perf_counter; t0=T()
        if s.k==0:
            if s.stale is not None: new.enthalpy_j_per_m3[...]=old.enthalpy_j_per_m3; new.temperature_k[...]=old.temperature_k
            s.a.enthalpy_j_per_m3[...]=old.enthalpy_j_per_m3[s.crop]; s.a.temperature_k[...]=old.temperature_k[s.crop]
            s.gh,s.gt=s.a.enthalpy_j_per_m3[s.ghost],s.a.temperature_k[s.ghost]; s.start=old
        t1=T(); a,b=s.a,s.b
        s.inner.advance(a,b,dt); t2=T()
        for i,g,full,A,B,R,half,area,acc in s.faces:
            Ti,Tg=a.temperature_k[i],a.temperature_k[g]
            acc+=dt*area/(half/s._k(A,Ti)+R+half/s._k(B,Tg))*(Ti-Tg)   # J into the ghost cell
        t3=T()
        b.enthalpy_j_per_m3[s.ghost]=s.gh; b.temperature_k[s.ghost]=s.gt
        s.a,s.b=b,a; s.k+=1; s.since+=dt; t4=T(); t5=t4
        if s.k==s.m:   # long step of the sand from its state at the start
            s.outer.advance(old,new,s.since); t5=T()
            V=s.p.cell_volume_m3
            for i,g,full,A,B,R,half,area,acc in s.faces:
                h=new.enthalpy_j_per_m3[full]+acc/V; new.enthalpy_j_per_m3[full]=h
                tt=np.empty(h.shape)
                for n,tab in s.p.enthalpy_tables.items():
                    q=B==n
                    if q.any(): tt[q]=tab.temperature_k(h[q])
                new.temperature_k[full]=tt; acc[...]=0.
            s.k=0; s.since=0.
        new.enthalpy_j_per_m3[s.box]=b.enthalpy_j_per_m3[s.inner_in_crop]; new.temperature_k[s.box]=b.temperature_k[s.inner_in_crop]
        s.pending_j=sum(float(f[-1].sum()) for f in s.faces); t6=T()
        s.t["copy"]+=t1-t0+t4-t3+t6-t5; s.t["inner"]+=t2-t1; s.t["flux"]+=t3-t2; s.t["outer"]+=t5-t4
        return 0.
