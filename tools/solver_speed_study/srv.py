import time,sys
from common import *
got={}
class Keep(NativeUpdateStep):
    split=None
    def __init__(s,p): super().__init__(p); got["s"]=s
    def advance(s,o,n,dt): got.update(o=o,n=n,dt=dt); return super().advance(o,n,dt)
prepare("box",Keep); s=got["s"]
print("ready",flush=True)
for l in sys.stdin:
    best=[]
    for _ in range(10):
        a=time.perf_counter(); NativeUpdateStep.advance(s,got["o"],got["n"],got["dt"]); best.append(time.perf_counter()-a)
    print(sorted(best)[4],flush=True)
