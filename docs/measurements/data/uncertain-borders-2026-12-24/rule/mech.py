from issue import *; from scan import crankp; from split import split
S={k:v for k,v in ISSUE.items()}
S["crankB"]=(lambda:crankp(25,22,18,60,110,40,50,40),1.9); S["crankC"]=(lambda:crankp(25,22,22,70,100,36,40,35),1.9)
for n in sys.argv[1:]:
    f,h=S[n]; vf=mesh_mm(f()); print(n)
    for i,p in enumerate(POSES):
        fl,R=field_of(vf,p,h); a,k=analyze(fl); r=record(a,R); args,res=k["split"][0]; o=np.argsort([z["core"][0]*1e3+z["core"][1]+z["r"] for z in r]); vx=fl.grid.voxel_volume_m3*1e6
        inf={}; b=split(*args,info=inf); assert (b==res).all()
        def V(x): return " ".join("%6.1f"%(vx*c) for c in np.bincount(x,minlength=len(r))[o])
        print(i,"diag %.2f steps"%(inf["diag"]*1e3),[["%.2f"%(x*1e3) for x in s][:6] for s in inf["steps"]][:4],"by ascent %.0f%%"%(100*np.mean(inf["phase"]==3)))
        print("    first",V(args[0]),"| now",V(res)); 
        for q in (.25,.5,1.): print("    below",q,V(split(*args,below=q)))
