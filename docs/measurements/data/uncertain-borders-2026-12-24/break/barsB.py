"""Claim B: border position on bars, before and after; and passes. Also a guarded variant (hindsight)."""
from kit import *; import castings as CA, inspect
src=inspect.getsource(S0)
def guarded():
    a="grow(values >= step[-1])"
    b="grow(values >= min(step[-1], max(step[-1] - tolerance, levels[0] + tolerance if levels else 0.0)))"
    ns={}; exec(compile(src.replace(a,b),"g","exec"),hs.__dict__,ns); return ns["_split_at_narrowest_stretch"]
GU=guarded()
def runf(fl,f):
    hs._split_at_narrowest_stretch=f
    try: return hs.find_hot_spots(fl)
    finally: hs._split_at_narrowest_stretch=S0
FS=(("now",S0),("fix",mysplit(.5)),("guarded",GU))
if __name__=="__main__":
    vf,h,_=CA.casting("shaft2"); 
    for p in ((0,0,0),(0,0,1),(0,0,2),(0,0,3),(0,1,2)):
        fl,R=field_of(vf,p,h); X=(centers(fl)[1]@R)[:,0]; s=str(p)
        for nm,f in FS:
            a=runf(fl,f); z=a.zones[fl.grid.mask]; o=[]
            for lo,hi in ((30.2,102.1),(132.3,224.5)):
                zl=np.bincount(z[(X>lo-20)&(X<lo-5)]).argmax(); m=(X>lo)&(X<hi); o.append("%.0f"%(lo+(hi-lo)*np.mean(z[m]==zl)))
            s+=" | %s borders x=%s"%(nm,o)
        print("shaft2, bars 30..102 (middle 66) and 132..224 (d 18.8 to 203, then 22.6)",s,flush=True)
    g=2*3**.5; tot={}
    for n in (.55,.7,.85,1.05):
        w=24; w2=w-2*n*g; vf=mesh_mm(fuse(box((0,0,0),(44,)*3),box((144,0,0),(44,)*3),box((-144,0,0),(44,)*3),box((72,0,0),(102,w,w)),box((-72,0,0),(102,w2,w2))))
        for p in ((0,0,0),(0,0,1),(0,0,2),(0,0,3),(0,1,2),(7,11,15),(25,-40,33),(-61,18,77)):
            fl,R=field_of(vf,p,2.0); X=(centers(fl)[1]@R)[:,0]; s="3 cubes 44, bars 24 and %.1f long 100, h 2, pose %s: thin bar held by the middle cube"%(w2,p)
            for nm,f in FS:
                a=runf(fl,f); z=a.zones[fl.grid.mask]; zl=np.bincount(z[abs(X)<15]).argmax(); m=(X<-24)&(X>-120); q=100*np.mean(z[m]==zl); s+=" | %s %.0f%%"%(nm,q); tot.setdefault((n,nm),[]).append(abs(q-50))
            print(s,flush=True)
    print({k:round(max(v),1) for k,v in tot.items()})
