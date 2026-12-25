import json,glob
from variants import D
src={}
for l in open(D/"reg_off.jsonl"):
    r=json.loads(l); src.setdefault(r["i"],r)
R=[json.loads(l) for f in glob.glob("variants_*_*.jsonl") for l in open(f)]
m=lambda t:100*(t[1]-t[0])/max(t)
for v in ("v4","v3"):
    print(v)
    for r in sorted(R,key=lambda r:-max(abs(m(x)-m(r["b"])) for x in r[v]))[:7]:
        print(r["i"],[g/4 for g in src[r["i"]]["g"]],"h %.0f"%src[r["i"]]["h"],"true %.1f"%m(r["b"]),{k:[round(m(x),1) for x in r[k]] for k in ("s","v3","v4")},"times true",[round(x,1) for x in r["b"]],v,[[round(y,1) for y in x] for x in r[v]])
