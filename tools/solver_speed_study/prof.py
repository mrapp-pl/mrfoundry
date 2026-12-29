from common import *
from functools import partial
import json
class Timed:
    name="timed"
    def __init__(s,problem,threads):
        s.core=NativeUpdateStep(problem,threads=threads); s.t=0.;s.n=0; s.problem=problem; Timed.last=s
    def advance(s,o,n,dt):
        a=time.perf_counter(); r=s.core.advance(o,n,dt); s.t+=time.perf_counter()-a; s.n+=1; return r
for name in H:
    for th in (1,2,4):
        a=time.perf_counter(); p=prepare(name,partial(Timed,threads=th)); pre=time.perf_counter()-a
        a=time.perf_counter(); r=p.run().result; run=time.perf_counter()-a
        s=Timed.last; ids=s.problem.material_ids; m=np.concatenate([c for k,c in s.problem.cells_of.items() if k==1])
        print(json.dumps(dict(name=name,threads=th,cells=int(ids.size),cells_by_id={int(k):int(c.size) for k,c in s.problem.cells_of.items()},prepare_s=round(pre,2),run_s=round(run,1),step_s=round(s.t,1),steps=s.n,ms_per_step=round(1e3*s.t/s.n,2),ns_per_cell=round(1e9*s.t/s.n/ids.size,1),between_share=round(1-s.t/run,3),limit=r.time_step.limiting_material,dt=r.time_step.time_step_s,tf=float(np.nanmax(r.solidification_time_s)))),flush=True)
