from common import *
from mrfoundry.solid.update_step import ThermalState
import sys
from multiprocessing import Pool
class Keep:
    name="k"
    def __init__(s,p): Keep.p=p; s.c=NativeUpdateStep(p,threads=4)
    def advance(s,o,n,dt): return s.c.advance(o,n,dt)
def state(h):
    p=prepare("box",Keep,h=h,end=20.); r=p.run().result; pr=Keep.p
    T=np.nan_to_num(r.outputs[-1].temperature_k); H_=pr.per_cell(lambda n,c:pr.enthalpy_tables[n].enthalpy_j_per_m3(T.reshape(-1)[c]))
    return pr,ThermalState(np.ascontiguousarray(H_),np.ascontiguousarray(pr.temperature_k(H_))),r.time_step.time_step_s
def bench(pr,o,dt,th,n=200):
    s=NativeUpdateStep(pr,threads=th); w=ThermalState.empty(pr.shape); t=[]
    for _ in range(n): a=time.perf_counter(); s.advance(o,w,dt); t.append(time.perf_counter()-a)
    return 1e3*float(np.median(t))
def job(_): return bench(*G,1)
for h in (8e-3,4e-3,1.86e-3,1.2e-3):
    G=state(h); n=G[0].material_ids.size
    b=[bench(*G,t) for t in (1,2,3,4)]
    with Pool(4) as q: par=q.map(job,range(4))
    print(n,"ms per step, threads 1-4:",[round(x,3) for x in b],"| 4 separate processes, 1 thread each:",[round(x,3) for x in par],flush=True)
