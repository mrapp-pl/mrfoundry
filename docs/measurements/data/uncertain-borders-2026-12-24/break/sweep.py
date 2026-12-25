"""Spread against below; guarded variant; share of the wall ridge above the floor."""
from kit import *; from new import match,sp; import castings as CA, mine; C1=dict(mine.C); import mine2; C1.update(mine2.C); from barsB import runf,GU
FS=[("0",S0)]+[(str(b),mysplit(b)) for b in (.25,.4,.5,.6,.75,1.,1.5)]+[("guard.5",GU)]
for n in sys.argv[1:]:
    if n in C1: f,h,_,_=C1[n]; vf=mesh_mm(f()); P=mine.P8
    else: vf,h,_=CA.casting(n); P=CA.POSES10
    r={k:[] for k,_ in FS}; ps=[]
    for p in P:
        fl,R=field_of(vf,p,h); X=centers(fl)[1]; a,k=run(fl,0); A=k[0]; g=float(np.linalg.norm(A[6])); ps.append(np.round(np.array(hs._contact_passes(A[0],A[1],A[3],A[4],A[5]))/g,2).tolist())
        for nm,f in FS: r[nm].append((runf(fl,f).zones,X,R,fl))
    s=[]
    for nm in r:
        m=match(r[nm]); V=np.array([np.bincount(z[z>0])[1:][j]*vf[2]/len(x) for (z,x,_,_),j in zip(r[nm],m) if j is not None]); s.append("%s: %.0f%%"%(nm,max(sp(v) for v in V.T)))
    print(n,"largest norm spread | "," ".join(s)); print("   passes/g per pose",[q[:4]+(["..",len(q)] if len(q)>4 else []) for q in ps],flush=True)
