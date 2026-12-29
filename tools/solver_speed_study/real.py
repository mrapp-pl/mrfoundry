import sys,time,numpy as np
from functools import partial
from common import *
tag,threads,names=sys.argv[1],int(sys.argv[2]),sys.argv[3:]
for n in names:
    p=prepare(n,partial(NativeUpdateStep,threads=threads),h=1.6500001e-3 if n=="plate" else None)
    a=time.perf_counter(); r=p.run().result; run=time.perf_counter()-a
    t=np.asarray(r.solidification_time_s); np.save(f"real_{n.replace(' ','_')}_{tag}_{threads}.npy",t)
    o=r.outputs[-1]; est=p.estimate.duration_s*r.time_step.step_count/p.estimate.time_steps
    print(tag,threads,n,"run %.1f s; estimate to the end time %.1f, share of steps %.2f; steps %d; long %s; last %.4f mean %.4f; balance %.1e"%(run,p.estimate.duration_s,r.time_step.step_count/p.estimate.time_steps,r.time_step.step_count,r.provenance["time_step"].get("long_mold_steps"),np.nanmax(t),np.nanmean(t),abs(o.stored_heat_change_j-o.outer_heat_j)),flush=True)
