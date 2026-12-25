"""Evaluation of blocks3.py; written before the counted runs. usage: blocks_eval.py FILE"""
import json,sys
TIE=2.; mar=lambda t:100*(t[1]-t[0])/max(t)
R=sorted((json.loads(l) for l in open(sys.argv[1])),key=lambda r:r["i"]); C=[r for r in R if "runs" in r][:60]
print("draws",len(R),"counted",len(C),"skipped",{k:sum(r.get("skipped")==k for r in R) for k in {r.get("skipped") for r in R} if k})
rules={"S":lambda r:r["smallest_voxels"]<4,"V5":lambda r:r["volume_error"][1]-r["volume_error"][0]>5,"V10":lambda r:r["volume_error"][1]-r["volume_error"][0]>10}
rules|={"S or V5":lambda r:rules["S"](r) or rules["V5"](r),"S and V5":lambda r:rules["S"](r) and rules["V5"](r),"|V|5":lambda r:abs(r["volume_error"][1]-r["volume_error"][0])>5}
def table(name,cases,keep):
    X=[(c,r,mar(c["ref"]),None if r["t"] is None else mar(r["t"])) for c in cases for r in c["runs"] if keep(r)]
    lost=sum(x[3] is None for x in X); X=[x for x in X if x[3] is not None]; tie=[x for x in X if abs(x[2])<=TIE]; N=[x for x in X if abs(x[2])>TIE]
    late=[x for x in N if x[2]<0<x[3]]; early=[x for x in N if x[3]<=0<x[2]]; right=[x for x in N if x[2]*x[3]>0]
    print(f"\n{name}: runs {len(X)} (no riser or casting voxel: {lost}), ties {len(tie)}, wrongly later {len(late)} in {len({x[0]['i'] for x in late})} castings, wrongly earlier {len(early)} in {len({x[0]['i'] for x in early})}, right {len(right)}")
    for n,f in rules.items():
        q=lambda L:f"{sum(f(x[1]) for x in L)}/{len(L)}"; print(f"  {n:9s} finds wrongly later {q(late):>8s}  wrongly earlier {q(early):>8s}  false on right {q(right):>8s}  warns in {q(X)}")
    e=sorted(abs(x[3]-x[2]) for x in X); print("  margin error: median",round(e[len(e)//2],1),"largest",round(e[-1],1)) if e else None
neck=lambda c:c["q"]["neck"][2]>0
for w,cs in (("all",C),("with neck",[c for c in C if neck(c)]),("without neck",[c for c in C if not neck(c)])):
    table(w+", automatic grid",cs,lambda r:r["kind"]=="auto"); table(w+", given grids",cs,lambda r:r["kind"]=="given")
for k in (2,3,4,5,6): table(f"given, {k} voxels across the thinnest size of casting and riser",C,lambda r:r.get("k")==k)
