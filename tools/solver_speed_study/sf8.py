from common import *
from functools import partial
from lts import Sub
import json
for n in H:
    ref=None
    for lab,step,sf in (("today",NativeUpdateStep,None),("0.75",NativeUpdateStep,.75),("lts11 0.75",partial(Sub,m=11,margin=1),.75)):
        p=prepare(n,step,sf=sf); a=time.perf_counter(); r=p.run(); run=time.perf_counter()-a; r=r.result
        ts=np.asarray(r.solidification_time_s); ref=ref or (np.nanmax(ts),run,ts); q=np.isfinite(ts)
        x=run-sum(Sub.last.t[k] for k in ("flux","copy")) if "lts" in lab else run
        print(n,lab,"run %.1f s ideal %.1f"%(run,x),"tf %+.3f%% mean %+.3f%% p99 %.2f%%"%(100*(np.nanmax(ts)/ref[0]-1),100*(ts[q].mean()/ref[2][q].mean()-1),100*np.percentile(np.abs(ts-ref[2])[q]/ref[2][q],99)),flush=True)
