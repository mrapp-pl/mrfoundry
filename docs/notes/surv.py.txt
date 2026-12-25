import json,sys,os
O=os.environ.get("MUT_OUT",os.path.dirname(os.path.abspath(__file__))+"/out")
for m in sys.argv[1:]:
    print("##",m)
    for l in sorted(open(f"{O}/{m}.res.jsonl"),key=lambda l:json.loads(l)["id"]):
        r=json.loads(l)
        if r["status"]!="killed": print(r["id"],f'L{r["line"]}',r["fn"],r["kind"],r["status"],"|",r["old"][:110],"=>",r["new"][:110])
