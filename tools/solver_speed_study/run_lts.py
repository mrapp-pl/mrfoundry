from common import *
from functools import partial
from lts import Sub
import json,sys
TF={}
def stat(p,r,s,run):
    ts=r.solidification_time_s; o=r.outputs[-1]
    return ts,o
for name in H:
    base=None
    for lab,step in [("today",partial(NativeUpdateStep,threads=1))]+[("m%d g%d"%(m,g),partial(Sub,m=m,margin=g)) for m,g in ((1,1),(11,0),(11,1),(11,3),(5,1),(20,1))]:
        p=prepare(name,step); a=time.perf_counter(); r=p.run().result; run=time.perf_counter()-a
        ts=np.asarray(r.solidification_time_s); q=np.isfinite(ts); o=r.outputs[-1]
        d=dict(name=name,case=lab,run_s=round(run,1),steps=r.time_step.step_count,tf=round(float(ts[q].max()),4),mean=round(float(ts[q].mean()),4))
        if base is None: base=(ts,r.liquidus_time_s,run); pour=None; d["stored_J"]=o.stored_heat_change_j
        else:
            e=(ts-base[0])[q]; s=Sub.last; tq=s.t
            d.update(tf_err=f"{100*(ts[q].max()/base[0][q].max()-1):+.3f}%",mean_err=f"{100*(ts[q].mean()/base[0][q].mean()-1):+.3f}%",cell_max_s=round(float(np.abs(e).max()),3),cell_p99_rel=f"{100*np.percentile(np.abs(e)/base[0][q],99):.2f}%",speedup=round(base[2]/run,2),parts={k:round(v,1) for k,v in tq.items()},
              balance_J=o.stored_heat_change_j+s.pending_j, stored_J=o.stored_heat_change_j)
        print(json.dumps(d),flush=True)
