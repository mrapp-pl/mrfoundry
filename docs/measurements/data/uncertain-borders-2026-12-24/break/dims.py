import castings as CA, numpy as np, re, inspect
src=inspect.getsource(CA.make)
import lib
for n in ("shaft2","ribbed2"):
    r=np.random.default_rng([2557,CA.names.index(n)])
    for f in ("cyl","box"):
        o=getattr(lib,f)
        def w(*a,o=o,f=f): print(n,f,[tuple(round(float(q),1) for q in x) if isinstance(x,tuple) else round(float(x),1) for x in a]); return o(*a)
        setattr(CA,f,w)
    CA.make(n[:-1],r)
