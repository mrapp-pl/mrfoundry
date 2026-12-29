from common import *
from functools import partial
from lts import Sub
import json
for name in H:
    ref=None
    for lab,step,sf in (("today 0.5",NativeUpdateStep,None),("0.25",NativeUpdateStep,.25),("0.7",NativeUpdateStep,.7),("0.95",NativeUpdateStep,.95),("lts6 g1 0.95",partial(Sub,m=6,margin=1),.95),("lts11 g1 0.95",partial(Sub,m=11,margin=1),.95)):
        p=prepare(name,step,sf=sf); a=time.perf_counter(); r=p.run().result; run=time.perf_counter()-a
        ts=np.asarray(r.solidification_time_s); q=np.isfinite(ts); o=r.outputs[-1]
        d=dict(name=name,case=lab,run_s=round(run,1),steps=r.time_step.step_count,tf=round(float(ts[q].max()),3),mean=round(float(ts[q].mean()),3))
        if ref is None: ref=(ts,run)
        else:
            e=np.abs(ts-ref[0])[q]; d.update(tf_err=f"{100*(ts[q].max()/ref[0][q].max()-1):+.3f}%",mean_err=f"{100*(ts[q].mean()/ref[0][q].mean()-1):+.3f}%",p99=f"{100*np.percentile(e/ref[0][q],99):.2f}%",speedup=round(ref[1]/run,2))
            if "lts" in lab: d["parts"]={k:round(v,1) for k,v in Sub.last.t.items()}
        print(json.dumps(d),flush=True)
