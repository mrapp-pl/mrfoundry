from common import *
from functools import partial
from lts import Sub
import json
class Shape:
    name="s"
    def __init__(s,p): Shape.p=p; s.c=NativeUpdateStep(p)
    def advance(s,*a): return s.c.advance(*a)
def shares(n,h):
    prepare(n,Shape,h=h,end=5.); i=Shape.p.material_ids; w=np.argwhere(i==1); return i.size,(i==1).mean(),np.prod(np.ptp(w,axis=0)+3)/i.size
own={"plate":1.65e-3,"T":2.1052631578947367e-3,"rib fillet":1.67e-3,"stepped shaft":2.2850038445732945e-3,"cast bracket":1.6e-3,"I":2.1052631578947367e-3,"riser on box":2.127659574468085e-3,**H}
for n,h in own.items():
    c,a,b=shares(n,h*1.0000001); print(json.dumps(dict(name=n,cells=int(c),metal=round(float(a),3),box=round(float(b),3))),flush=True)
for n,h,end in (("box",None,900.),("flanged hub",None,900.),("cast bracket",1.6e-3,60.),("plate",1.65e-3,900.)):
    ref=None
    for lab,step,sf in (("today",NativeUpdateStep,None),("0.95",NativeUpdateStep,.95),("lts11 0.5",partial(Sub,m=11,margin=1),None),("lts11 0.95",partial(Sub,m=11,margin=1),.95)):
        p=prepare(n,step,h=h and h*1.0000001,sf=sf,end=end); a=time.perf_counter(); r=p.run().result; run=time.perf_counter()-a
        ts=np.asarray(r.solidification_time_s); loc=ts-np.asarray(r.liquidus_time_s); T=np.asarray(r.outputs[-1].temperature_k)
        d=dict(name=n,case=lab,run_s=round(run,1),solid=round(float(np.isfinite(ts).sum()),0),tf=float(np.nanmax(ts)),last=[int(x) for x in np.unravel_index(np.nanargmax(ts),ts.shape)],pmem=None)
        if ref is None: ref=(ts,loc,run,T)
        else:
            q=np.isfinite(ts)&np.isfinite(ref[0]); L=np.abs(loc-ref[1])[q]/np.maximum(ref[1][q],1e-9)
            d.update(tf_err=round(100*(np.nanmax(ts)/np.nanmax(ref[0])-1),3),p99=round(float(100*np.percentile(np.abs(ts-ref[0])[q]/ref[0][q],99)),2),local_p50=round(float(100*np.median(L)),2),local_p99=round(float(100*np.percentile(L,99)),2),speedup=round(ref[2]/run,2))
            if "lts" in lab: s=Sub.last; d["parts"]={k:round(v,1) for k,v in s.t.items()}; d["ideal_s"]=round(run-s.t["flux"]-s.t["copy"],1); d["extra_state_MB"]=round(4*8*s.cid.size/1e6,1)
        print(json.dumps(d),flush=True)
