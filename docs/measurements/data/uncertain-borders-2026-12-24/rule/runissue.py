from issue import *
names=sys.argv[1:] or list(ISSUE)
for n in names:
    f,h=ISSUE[n]; vf=mesh_mm(f()); print(n,"V=%.1f cm3"%vf[2],flush=True); out=[]
    for i,p in enumerate(POSES):
        t=time.time(); fl,R=field_of(vf,p,h); t1=time.time(); a,k=analyze(fl); r=record(a,R); out.append(r)
        print(i,"in=%d t_field %.1f t_hs %.1f split %.2f |"%(fl.grid.mask.sum(),t1-t,k["t"],k.get("t_split",0)),"  ".join("(%.0f %.0f %.0f) r%.1f V%.1f%s%s"%(*z["core"],z["r"],z["V"],"[%d]"%(100*z["warn"]) if z["warn"] else "","u" if z["other"] else "") for z in sorted(r,key=lambda z:z["core"])),flush=True)
    json.dump(out,open(f"../rule/raw/issue_{n}.json","w"))
