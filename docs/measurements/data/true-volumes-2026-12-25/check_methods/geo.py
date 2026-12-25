from a import *
bad=0;n=0;wid=[];far=0;tot=0
for tag,RS,CS in (("fresh",FB,C),("old",OR,O)):
    for i,r in RS.items():
        g=CS[i]["g"]; ms=r["ms"]
        for o in range(4):
            a=a4.ids(g,ms,1,o)[:,:,0]; q=moved(a,g,o,ms); tv,tw=body(g,o,ms); f=a.ravel(); n+=1
            # independent areas from the drawing: perimeter pieces
            cw,ch,nw,nh,rw,rh=[v/4 for v in g]; low=nw if nh else rw
            per={(1,2):ch+cw+max(cw-low,0),(1,3):min(cw,low),(2,3):nh+rh+rw+(rw-nw if nh else 0)+max(low-cw,0)}
            for b in(1,3): bad+=abs(q.vol[f==b].sum()-tv[b])>1e-9
            for p in per: bad+=abs(sum(l[2][(np.minimum(f[l[0]],f[l[1]])==p[0])&(np.maximum(f[l[0]],f[l[1]])==p[1])].sum() for l in q.links)-per[p])>1e-9
            # per cell: faces up/down must sum to own width
            up=np.bincount(q.links[1][0],q.links[1][2],a.size).reshape(a.shape)[:,:-1]; dn=np.bincount(q.links[1][1],q.links[1][2],a.size).reshape(a.shape)[:,1:]
            wx=(q.vol.reshape(a.shape)/np.r_[0][None] if False else None)
            d=q.links[1][0]//a.shape[1]!=q.links[1][1]//a.shape[1]; far+=(d).sum(); tot+=d.size
            bad+=abs(up.sum(0)-a.shape[0]).max()>1e-9; bad+=abs(dn.sum(0)-a.shape[0]).max()>1e-9
print("geometry v4 2D runs",n,"violations",bad,"diagonal links",far,"of",tot)
import inspect; from mrfoundry.solid import RunSettings; print(inspect.signature(RunSettings))
# rounding bias of today's method and in/out of tie
rx=[];ry=[]
for i,r in FB.items():
    for o in range(4):
        a=a4.ids(C[i]["g"],r["ms"],1,o)[:,:,0]; g=C[i]["g"]; rx.append((a==1).any(1).sum()-g[0]/4); ry.append((a==1).any(0).sum()-g[1]/4)
print("half width of casting: mean rounding (voxels) %.3f; height %.3f"%(np.mean(rx),np.mean(ry)))
# warning rule: per case, held-out
from collections import defaultdict
with contextlib.redirect_stdout(io.StringIO()):
    import which_warning as W
w=W.wrong
for tag in("old","fresh"):
    s=np.array([r[0]==tag for r in W.rows]); d=W.vr-W.va
    print(tag,"runs",s.sum(),"wrong",(w&s).sum(),"cases",len({W.rows[k][1] for k in np.flatnonzero(w&s)}),{L:("warn %.0f%%"%(100*(d[s]>L).mean()),"finds",int((d>L)[w&s].sum())) for L in(5,10)})
print("vr-va of wrong runs",sorted((W.vr-W.va)[w].round(1)))
near=(W.true<-1)&(W.true>-10); print("runs with true -10..-1:",near.sum(),"warned by >5:",((W.vr-W.va>5)&near).sum())
d=W.vr-W.va; ew=(W.run_<0)&(W.true>1); print("wrong EARLIER runs, true>1:",ew.sum(),"(vr-va)",d[ew].round(1)); print("runs with true<0 & said later",((W.run_>0)&(W.true<0)).sum(),"found >5",((d>5)&(W.run_>0)&(W.true<0)).sum())
print("corr all %.2f"%np.corrcoef(W.run_-W.true,d)[0,1])
# wall error difference as alternative in 'fresh'
