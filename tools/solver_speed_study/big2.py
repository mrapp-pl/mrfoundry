from common import *
from functools import partial
from lts2 import Sub2
for n,h in (*((k,None) for k in H),("plate",1.65e-3)):
    ref=None
    for lab,sf,kw in (("today",.5,None),("factor 0.75",.75,None),("sub 0.5",.5,dict(share=.01)),("sub 0.75",.75,dict(share=.01))):
        p=prepare(n,NativeUpdateStep if kw is None else partial(Sub2,metal=(1,),factor=sf,**kw),h=h and h*1.0000001,sf=sf)
        a=time.perf_counter(); r=p.run().result; run=time.perf_counter()-a; ts=np.asarray(r.solidification_time_s); q=np.isfinite(ts); ref=ref or (ts,run)
        x=run; e=""
        if kw: s=Sub2.last; x=run-s.t["flux"]-s.t["copy"]; e=" m %d long %d short %d parts %s bal %.0e MB %.1f"%(s.most,s.long_steps,r.time_step.step_count,{k:round(v,1) for k,v in s.t.items()},abs(r.outputs[-1].stored_heat_change_j+s.pending_j),4*8*s.cid.size/1e6)
        print(n,lab,"run %.1f expected %.1f"%(run,x),"last %+.3f mean %+.3f p99 %.2f"%(100*(ts[q].max()/ref[0][q].max()-1),100*(ts[q].mean()/ref[0][q].mean()-1),100*np.percentile(np.abs(ts-ref[0])[q]/ref[0][q],99)),e,flush=True)
