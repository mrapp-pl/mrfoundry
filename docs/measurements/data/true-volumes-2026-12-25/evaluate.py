from extra import *
def m(t): assert len(t)==2; return 100*(t[1]-t[0])/max(t)
def margins(name,src,keys):
    tr=np.array([m(r["b"]) for r in src]); print(f"\n{name}: {len(src)} cases")
    for v in keys:
        if any(v not in r for r in src): src_=[(r,t) for r,t in zip(src,tr) if v in r]
        else: src_=list(zip(src,tr))
        if not src_: continue
        M=np.array([[m(x) for x in r[v]] for r,_ in src_]); t=np.array([t for _,t in src_])[:,None]; e=M-t; w=(M>0)&(t<-1); w0=(M>0)&(t<0)
        tc=np.array([[[100*(x[k]/r["b"][k]-1) for k in (0,1)] for x in r[v]] for r,_ in src_]); sp=M.max(1)-M.min(1)
        print(f"  {v:5} n {len(src_)} |e| median {np.median(abs(e)):.2f} p90 {np.percentile(abs(e),90):.1f} max {abs(e).max():.1f} | wrong 'later' with true<-1: {w.any(1).sum()} cases, true<0: {w0.any(1).sum()}, largest false margin {M[w0].max() if w0.any() else 0:.1f} | too large by at most {e.max():.1f} | spread median {np.median(sp):.1f} max {sp.max():.1f} | time error casting {np.median(tc[...,0]):+.1f}, riser {np.median(tc[...,1]):+.1f} | abs {np.median(abs(tc)):.1f} max {abs(tc).max():.0f}")
def join(a,b):
    for i,r in a.items():
        if i in b: r.update({k:v for k,v in b[i].items() if k!="i"})
    return list(a.values())
def all_(p): return {r["i"]:r for f in glob.glob(p) for r in map(json.loads,open(f))}
old=join(all_("variants_*.jsonl"),all_("extra_old.jsonl")); margins("A4's 53 cases, along the grid",old,("s","v2","v3","v3r","v4"))
fb=join(load("fresh_blocks_*.jsonl"),all_("extra_blocks.jsonl")); margins("fresh blocks along the grid",fb,("s","v3","v3r","v4")); margins("fresh blocks turned",fb,("ts","tv3","tv3r"))
if glob.glob("fresh_3d_*.jsonl"): margins("fresh blocks in 3D",join(load("fresh_3d_*.jsonl"),all_("extra_3d.jsonl")),("s","v2","v3","v3r","v4"))
ro=join(load("fresh_round_*.jsonl"),all_("extra_round.jsonl")); print("\nround bars",len(ro),"R",sorted(round(r["R"],1) for r in ro))
for sel,nm in ((lambda r:True,"all"),(lambda r:r["R"]<3,"R<3"),(lambda r:r["R"]>=3,"R>=3"),(lambda r:r["h"]==math.inf,"perfect contact"),(lambda r:r["h"]<math.inf,"with resistance")):
    q=[r for r in ro if sel(r)]
    if not q: continue
    print(" ",nm,len(q),end=" ")
    for v in ("s","v2","v3","v3r"):
        z=[r for r in q if v in r]
        if z: e=np.array([[100*(x/r["b"]-1) for x in r[v]] for r in z]); print(f"| {v} |e| {np.median(abs(e)):.1f} mean {e.mean():+.1f} max {abs(e).max():.0f} spread {np.median(e.max(1)-e.min(1)):.1f}",end=" ")
    print()
