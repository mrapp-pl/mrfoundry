"""Mechanism: of the metal that moves between the repo split and an ideal mirror split, where does its ridge read against the pass?"""
from kit import *; import mine; C1=dict(mine.C); import mine2; C1.update(mine2.C)
for n in ("thin5","angle_5.7","finref_9","tray107_8"):
    f,h,_,_=C1[n]; vf=mesh_mm(f())
    for p in mine.P8[:5]:
        fl,R=field_of(vf,p,h); a,k=run(fl,0); A=k[0]; g=float(np.linalg.norm(A[6])); z,v,asc,ins=A[:4]; top=min(hs._contact_passes(z,v,ins,A[4],A[5]))
        info={}; import split as SP; SP.split(*A,below=0,info=info); ph=info["phase"]; free=ph==3
        # end of the ascent of each free voxel before it meets divided metal: the last free voxel on its way = highest free ridge value it uses
        j=np.where(free,asc,np.arange(free.size)); nxt=asc.copy(); 
        # number of ascent links inside the free set, and the highest free value on the way
        best=np.where(free,v,0.); cur=np.arange(free.size); steps=np.zeros(free.size,int); act=free.copy()
        while act.any():
            best[act]=np.maximum(best[act],v[cur[act]]); cur[act]=asc[cur[act]]; steps[act]+=1; act&=free[cur]
        d=(top-best[free])/g; long=steps[free]>3
        print(n,p,"by ascent %.0f%% of metal; of it with a way > 3 voxels through undivided metal %.0f%%; the ridge there reads below the pass by (g) 5/50/95%%: %s; share within .5g %.0f%%"%(100*free.mean(),100*long.mean(),np.percentile(d[long],[5,50,95]).round(2) if long.any() else "-",100*np.mean(d[long]<=.5) if long.any() else 0),flush=True)
