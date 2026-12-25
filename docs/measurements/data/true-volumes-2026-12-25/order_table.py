"""Tables of order.py: rules V (volume difference above 5 %) and S (a size under 4 voxels), automatic grid, fitted grid, given grids."""
import json,glob,numpy as np
m=lambda t:100*(t[1]-t[0])/max(t[:2])
R=[(k,r) for k in ("plane","disc") for f in glob.glob(f"order_{k}_*.jsonl") for r in map(json.loads,open(f)) if "ref" in r]
def small(k,r,sp):
    L,W,H,l,w,h=[v*r["u"] for v in r["q"]]; return min(L/sp[0],l/sp[0],H/sp[2],h/sp[2])<4-1e-9
def judge(name,rows):   # rows: (case, true, run, V, S)
    if not rows: return
    c,t,x,v,s=map(np.array,zip(*rows)); s=s.astype(bool); tie=abs(t)<=2; bad=(t<-2)&(x>0); other=(t>2)&(x<0)
    print(f"{name}: {len(t)} runs, {len(set(c))} castings | ties {tie.sum()} | dangerous {bad.sum()} runs, {len(set(c[bad]))} castings | wrongly 'earlier' {other.sum()} | |margin error| median {np.median(abs(x-t)):.2f} p90 {np.percentile(abs(x-t),90):.1f} largest over {(x-t).max():.1f}")
    for n,w in (("V>5",v>5),("V>10",v>10),("S",s),("S or V>5",s|(v>5)),("S and V>5",s&(v>5))):
        print(f"    {n:10} hits {(w&bad).sum()}/{bad.sum()}, false {(w&~bad&~tie).sum()}/{(~bad&~tie).sum()}, warns {100*w.mean():.0f} %")
for k in ("plane","disc","all"):
    Q=[(a,r) for a,r in R if k in (a,"all")]
    judge(k+", automatic",[(a+str(r["i"]),m(r["ref"]),m(r["s"]),r["vol"][1]-r["vol"][0],small(a,r,r["sp"])) for a,r in Q])
    judge(k+", fitted to both",[(a+str(r["i"]),m(r["ref"]),m(r["fit"]),r["vol_fit"][1]-r["vol_fit"][0],small(a,r,r["sp_fit"])) for a,r in Q])
for n in (2,3,4,5,6,None):
    judge(f"disc, given {n or 'all'}",[(str(r["i"]),m(r["ref"]),m(g["run"]),g["vol"][1]-g["vol"][0],g["k"]<4) for a,r in R if a=="disc" for g in r.get("given",[]) if n in (None,g["k"])])
