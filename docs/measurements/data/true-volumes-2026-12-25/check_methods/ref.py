from a import *
import sys
part=int(sys.argv[1]); t00=time.time()
DONE={int(l.split()[1]) for f in glob.glob(HERE+"/ref?.txt") for l in open(f) if l.startswith("R")}
cases=sorted(FB.values(),key=lambda r:r["sec"])
for n,r in enumerate(cases):
    if n%2!=part or r["i"] in DONE or time.time()-t00>420: continue
    t0=time.time(); b=own.block2(C[r["i"]],r["ms"],8); print("R",r["i"],"ref %.2f own8 %.2f d %.2f"%(m(r["b"]),m(b),m(r["b"])-m(b)),"times ratio",(np.array(r["b"])/np.array(b)).round(4),"%.0fs"%(time.time()-t0),flush=True)
