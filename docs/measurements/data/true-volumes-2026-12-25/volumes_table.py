import json,numpy as np
R=[json.loads(l) for l in open("volumes.jsonl")]; print(len(R))
for s in ("block","round"):
    v=np.array([r[s]["vol"] for r in R]); a=np.array([r[s]["across"] for r in R])
    for k,n in ((0,"casting"),(1,"riser")): x=abs(v[:,k]); print(s,n,"median %.1f p90 %.1f max %.1f, >5%%: %.0f%%"%(np.median(x),np.percentile(x,90),x.max(),100*(x>5).mean()),"signed %.1f..%.1f"%(v[:,k].min(),v[:,k].max()))
    for lo,hi in ((0,6),(6,10),(10,99)):
        m=(a>=lo)&(a<hi); print("   riser voxels across",lo,hi,"n",m.sum(),">5%%: %.0f%%"%(100*(abs(v[m,1])>5).mean()) if m.any() else "")
w=np.array([max(abs(x) for x in r["walls"].values()) for r in R]); c=np.array([abs(r["block"]["vol"][0]) for r in R])
print("a wall >5% off:",(w>5).mean(),"of these the casting volume >5% off:",(c[w>5]>5).mean(),"; volume >5% without a wall:",((c>5)&(w<=5)).sum()); print("warnings",{q:sum(q in r["round"]["q"] for r in R) for q in {q for r in R for q in r["round"]["q"]}})
