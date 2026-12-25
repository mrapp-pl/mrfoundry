"""Study #2480: moved walls (v4) and one factor per body (v3) on the 50 new cases of study/riser-margin (set offnew).
Claims, written before the run: (1) v4 has no wrong order beyond a tie of 2 points; (2) its median margin error is at most half of
today's; (3) in case 39 (true -23.7, today up to +7.2) v4 says "riser earlier" at all four positions."""
from fresh import *
from evaluate import m
if __name__=="__main__":
    src={r["i"]:r for r in map(json.loads,open("offnew_a4.jsonl"))}; out="offnew_mine.jsonl"; done={json.loads(l)["i"] for l in open(out)} if os.path.exists(out) else set()
    for i,c in materials("offnew"):
        if i not in src or i in done: continue
        r=src[i]; g,ms=c["g"],r["ms"]; assert list(g)==list(r["g"]); rec=dict(i=i,b=r["b"][:2],s4=[x[:2] for x in r["s"]],s=[],v3=[],v4=[])
        for o in range(4):
            a=a4.ids(g,ms,1,o)
            for k in ("s","v3","v4"): rec[k].append(run(a,c,None if k=="s" else VARIANTS[k](a[:,:,0],g,o,ms))[0])
        open(out,"a").write(json.dumps(rec)+"\n"); print(i,"%.1f"%m(rec["b"]),{k:[round(m(x),1) for x in rec[k]] for k in ("s","v3","v4")},flush=True)
