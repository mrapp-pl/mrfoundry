"""Reference with 1 u for castings with a wrong run or a true margin of 1 to 4 points (amendment). usage: ref1.py PART PARTS"""
import sys; from blocks3 import *
R=sorted((json.loads(l) for l in open("blocks_joint.jsonl")),key=lambda r:r["i"]); C=[r for r in R if "runs" in r][:60]; f_="blocks_ref1.jsonl"
done={json.loads(l)["i"] for l in open(f_)} if os.path.exists(f_) else set()
W=[r for r in C if 1<=abs(mar(r["ref"]))<=4 or (abs(mar(r["ref"]))>2 and any(x["t"] and mar(x["t"])*mar(r["ref"])<=0 for x in r["runs"]))]
if sys.argv[1]=="list": print(len(W),"of",len(C),[r["i"] for r in W]); sys.exit()
for n,r in enumerate(W):
    if n%int(sys.argv[2])!=int(sys.argv[1]) or r["i"] in done: continue
    i=r["i"]; rng=np.random.default_rng([SEED["joint"],i]); mat=materials(rng); u=lu(rng,5e-4,2.5e-3); q=sizes(rng,i%2==1); assert abs(u-r["u"])<1e-15 and all(list(q[k])==list(r["q"][k]) for k in q)
    t0=time.time(); b=reference(q,u,mat,r["sand_u"],1); open(f_,"a").write(json.dumps(dict(i=i,ref1=b,ref2=r["ref"]))+"\n"); print(i,"2u %.2f 1u %.2f"%(mar(r["ref"]),mar(b)),round(time.time()-t0),flush=True)
