"""Study #2480: one grid fitted to casting, neck and riser, on the 60 block castings of study/riser-margin (blocks_joint.jsonl).
Claims, written before the run: (1) the median error of the margin is at most two thirds of that on the automatic grid, at a cell volume
within 5 %; (2) no wrong order beyond a tie of 2 points; (3) the largest error in either direction is not larger than on the automatic grid."""
from blocks3 import *
import itertools
def fit(q,sp0):
    fac=np.linspace(.87,1.15,57); best=[]
    for a in range(3):
        if a<2: seg=[(-q[k][a]/2,q[k][a]/2) for k in q if q[k][2]]
        else:
            seg=[];z=0
            for k in q:
                if q[k][2]: seg.append((z,z+q[k][2]))
                z+=q[k][2]
        c=[]
        for f in fac:
            s=sp0[a]*f; o=np.arange(0,1,.05)[:,None]; x=(np.arange(-60,61)[None]+.5+o)*s
            e=np.array([abs(((x>=p-1e-7)&(x<r-1e-7)).sum(1)*s/(r-p)-1) for p,r in seg]); j=min(range(len(o)),key=lambda j:(round(e[:,j].max(),6),round(e[:,j].sum(),6))); c.append((e[:,j].max(),f,float(o[j,0]*s)))
        best.append(c)
    pick=min(((round(sum(c[0] for c in t),6),round(abs(math.prod(c[1] for c in t)-1),6),t) for t in itertools.product(*best) if .95<=math.prod(c[1] for c in t)<=1.05))[2]
    return [s*c[1] for s,c in zip(sp0,pick)],[c[2] for c in pick]
if __name__=="__main__":
    C=[r for r in sorted(map(json.loads,open("blocks_joint.jsonl")),key=lambda r:r["i"]) if "runs" in r][:60]; f_="fit_blocks.jsonl"; done={json.loads(l)["i"] for l in open(f_)} if os.path.exists(f_) else set()
    for r in C:
        i=r["i"]
        if i in done: continue
        rng=np.random.default_rng([4417,i]); mat=materials(rng); u=lu(rng,5e-4,2.5e-3); q={k:tuple(v) for k,v in r["q"].items()}; assert abs(u-r["u"])<1e-15 and sizes(rng,i%2==1)==q
        A=r["runs"][0]; sp,off=fit(q,A["sp"]); n=one(q,u,mat,sp,off,r["sand_u"]); again=one(q,u,mat,A["sp"],A["off"],r["sand_u"]) if i<20 else None
        open(f_,"a").write(json.dumps(dict(i=i,ref=r["ref"],auto=A,fit=n,same=None if again is None else again["t"]==A["t"]))+"\n"); print(i,f"true {mar(r['ref']):.1f} auto {mar(A['t']):.1f} fit {mar(n['t']):.1f}",None if again is None else again["t"]==A["t"],flush=True)
