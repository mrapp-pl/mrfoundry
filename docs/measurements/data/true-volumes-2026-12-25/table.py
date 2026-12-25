import json,glob,numpy as np
R=[json.loads(l) for f in glob.glob("variants_*_*.jsonl") for l in open(f)]
m=lambda t:100*(t[1]-t[0])/max(t)
print("cases",len(R))
for v in ("s","v1g","v2","v3","v3d","v4"):
    e=np.array([[m(x)-m(r["b"]) for x in r[v]] for r in R]); tr=np.array([m(r["b"]) for r in R]); M=np.array([[m(x) for x in r[v]] for r in R])
    tc=np.array([[[100*(x[k]/r["b"][k]-1) for k in (0,1)] for x in r[v]] for r in R])
    wrong=(M>0)&(tr[:,None]<0); w1=(M>0)&(tr[:,None]<-1)
    spread=M.max(1)-M.min(1); near=np.abs(tr)<15
    print(f"{v:4} margin error median|e| {np.median(abs(e)):.1f} p90 {np.percentile(abs(e),90):.1f} max {abs(e).max():.1f} | later wrongly: cases {wrong.any(1).sum()} (true<-1: {w1.any(1).sum()}), largest false margin {M[wrong].max() if wrong.any() else 0:.1f} | over-estimate max {e.max():.1f}; |true|<15: p90 {np.percentile(abs(e[near]),90):.1f} max {abs(e[near]).max():.1f} over {e[near].max():.1f} | spread med {np.median(spread):.1f} max {spread.max():.1f} | time err casting med {np.median(tc[...,0]):.1f} [{tc[...,0].min():.0f},{tc[...,0].max():.0f}] riser {np.median(tc[...,1]):.1f} [{tc[...,1].min():.0f},{tc[...,1].max():.0f}]")
print("dt v/v1g:",{v:round(float(np.median([r[v+"_dt"]/r["v1g_dt"] for r in R])),2) for v in ("v2","v3","v3d","v4")})
for r in R:
    if r["i"] in (23,5,1,27,33): print(r["i"],"true %.1f"%m(r["b"]),{v:[round(m(x),1) for x in r[v]] for v in ("s","v2","v3","v3d","v4")})
