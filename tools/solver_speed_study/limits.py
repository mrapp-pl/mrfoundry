from common import *
from mrfoundry.solid.conduction import *
from mrfoundry.solid.conduction import AXES
import json
class Probe_:
    name="p"
    def __init__(s,problem): s.core=NativeUpdateStep(problem,threads=4); s.p=problem; s.k=0; s.t=0; s.act=[]; Probe_.last=s
    def advance(s,o,n,dt):
        r=s.core.advance(o,n,dt); s.k+=1; s.t+=dt
        if s.k%200==1:
            d=np.abs(n.temperature_k-o.temperature_k); sand=s.p.material_ids==2
            same=(n.enthalpy_j_per_m3==o.enthalpy_j_per_m3)
            s.act.append((s.t,float(np.mean(same[sand])),float(np.mean((d[sand]/dt)<1e-4)),float(np.mean((d[sand]/dt)<1e-3)),float(np.mean((d[sand]/dt)<1e-2))))
        return r
for name in H:
    p=prepare(name,Probe_); r=p.run().result; s=Probe_.last; pr=s.p
    lo,hi=pr.temperature_range_k
    cap=pr.per_cell(lambda n,_:pr.enthalpy_tables[n].minimum_heat_capacity_j_per_m3_k(lo,hi)); k=pr.per_cell(lambda n,_:pr.conductivity_tables[n].maximum_w_per_m_k(lo,hi))
    tot=np.zeros(pr.shape)
    for ax in AXES:
        g=pr.inner_conductances_w_per_k(k,ax,pr.contact_resistances_m2_k_per_w(ax)); tot[lower_cells(ax)]+=g; tot[upper_cells(ax)]+=g
    lim=pr.cell_volume_m3*cap/tot; ids=pr.material_ids
    touch=np.zeros(ids.shape,bool); m=ids==1
    for ax in AXES:
        touch[lower_cells(ax)]|=m[upper_cells(ax)]; touch[upper_cells(ax)]|=m[lower_cells(ax)]
    touch&=~m; w=np.argwhere(m); box=np.prod(np.ptp(w,axis=0)+1+2)/ids.size
    A=np.array(s.act); 
    print(name,dict(alloy=float(lim[m].min()),sand_touching=float(lim[touch].min()),sand_rest=float(lim[~m&~touch].min()),ratio_touch=round(float(lim[touch].min()/lim[m].min()),1),ratio_rest=round(float(lim[~m&~touch].min()/lim[m].min()),1),metal_share=round(float(m.mean()),3),metal_box_plus1=round(float(box),3)))
    print("  mean share of sand cells: bit-identical %.2f, <1e-4 K/s %.2f, <1e-3 %.2f, <1e-2 %.2f"%tuple(A[:,1:].mean(0)))
    print("  over time (t, identical, <1e-3):",[(round(a[0]),round(a[1],2),round(a[3],2)) for a in A[::max(1,len(A)//6)]],flush=True)
