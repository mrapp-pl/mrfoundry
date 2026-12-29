from cases import *
from lts2 import Sub2,own_limits
import json,time,sys
from functools import partial
h=3e-3
def go(ids,ma,ou,sf,step=NativeUpdateStep):
    a=time.perf_counter(); r=simulate_solidification(t.grid(ids,(h,)*3),ma,initial=FILL,settings=RunSettings(end_time_s=4000.,stop_when_solid=True,safety_factor=sf),outer=ou,update_step=step); return r,time.perf_counter()-a
only=sys.argv[1:] 
for name,ids,ma,ou in cases():
    if only and not any(o in name for o in only): continue
    ref,w=go(ids,ma,ou,.0625); tr=np.asarray(ref.solidification_time_s); q=np.isfinite(tr); print("==",name,ids.shape,"last %.2f s mean %.2f s"%(tr[q].max(),tr[q].mean()),flush=True)
    base=None
    for lab,sf,step in (("today 0.5",.5,None),("0.75",.75,None),("sub 0.5",.5,Sub2),("sub 0.75",.75,Sub2),("sub 0.5 1%",.5,.01),("sub 0.75 1%",.75,.01)):
        st=NativeUpdateStep if step is None else partial(Sub2,factor=sf,share=step if isinstance(step,float) else None)
        r,w=go(ids,ma,ou,sf,st); ts=np.asarray(r.solidification_time_s); e=ts-tr; o=r.outputs[-1]
        d=dict(case=lab,s=round(w,1),last=round(100*(ts[q].max()/tr[q].max()-1),3),mean=round(100*(ts[q].mean()/tr[q].mean()-1),3),p99=round(100*float(np.percentile(np.abs(e[q])/tr[q],99)),2))
        for k,n in ((M,"casting"),(R,"riser")):
            z=q&(ids==k)
            if (ids==R).any(): d["last_"+n]=round(100*(ts[z].max()/tr[z].max()-1),3)
        rel=abs(o.stored_heat_change_j); s=None
        pend=0.
        if step is not None:
            s=Sub2.last; L=s.most*s.dt; pend=s.pending_j; d.update(m=s.most,n_long=s.long_steps,n_short=r.time_step.step_count,slow_f=round(s.slow_factor,2),box=round(s.box_share,2),long_s=round(L,3),err_over_long=round(float((ts[q].max()-base[q].max())/L),2),mean_over_long=round(float((ts[q].mean()-base[q].mean())/L),2),worst_cell_over_long=round(float(np.abs(ts-base)[q].max()/L),2),Trange=[round(s.tmin,3),round(s.tmax,1)])
        elif lab=="today 0.5": base=ts
        q0=ids==M; heat=float(((ids==M)|(ids==R)).sum())*h**3*7000*(2.5e5+850*50)
        d["balance"]="%.0e"%(abs(o.stored_heat_change_j+pend-o.outer_heat_j)/heat); d["moved"]=int(np.abs(np.subtract(np.unravel_index(np.nanargmax(ts),ts.shape),np.unravel_index(np.nanargmax(tr),tr.shape))).max())
        print("  ",json.dumps(d),flush=True)
