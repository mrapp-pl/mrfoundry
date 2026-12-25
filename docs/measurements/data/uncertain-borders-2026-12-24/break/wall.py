"""Wall that gets thinner from A (x<0) to B: its mid-surface rises toward A everywhere, so its metal drains to A. Share given to B."""
from kit import *; import mine; C1=dict(mine.C); import mine2; C1.update(mine2.C)
for n,z0,x1 in (("wedge_5",0,38),("wedge_10",0,38),("wedgeB_4",5,48),("wedgeB_8",5,48)):
    f,h,_,_=C1[n]; vf=mesh_mm(f()); s=[]
    for b in (0,.25,.5,1.):
        q=[]
        for p in mine.P8:
            fl,R=field_of(vf,p,h); X=centers(fl)[1]@R; a,_=run(fl,b); z=a.zones[fl.grid.mask]; big=np.bincount(z[(X[:,0]>x1+8)]).argmax(); w=(abs(X[:,0])<x1)&(X[:,2]>z0); q.append(100*np.mean(z[w]==big))
        s.append("below %s: %s"%(b," ".join("%.0f"%x for x in q)))
    print(n,"wall metal given to B, % per pose |"," | ".join(s),flush=True)
