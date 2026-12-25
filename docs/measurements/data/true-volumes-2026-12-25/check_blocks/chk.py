from blocks3 import *
bad=[];side=[];ratio=[];n6=[];small=[]
for i in range(130):
    rng=np.random.default_rng([4417,i]); neck=i%2==1; mat=materials(rng); u=lu(rng,5e-4,2.5e-3); q=sizes(rng,neck); sp,off=auto(q,u)
    ax=grid(q,sp,off,3*max(sp)); a=paint(q,ax); col=(a!=2).any((0,1)); z=np.flatnonzero(col); gap=[k for k in range(z[0],z[-1]) if not col[k]]
    if gap: bad.append((i,q,[round(s,3) for s in sp]))
    f=[(q[k][j]/2-off[j])/sp[j]-.5 for k in ("neck","riser") for j in (0,1) if q[k][2]]; side.append(any(abs(v-round(v))<1e-6 for v in f))
    thin=min(q["casting"]+q["riser"]); ratio.append(min(sp)/2); n6.append(thin/6/2); small.append(thin/2)
print("sand layer between neck/riser/casting on the automatic grid:",len(bad)); [print(b) for b in bad]
print("side face of riser or neck on a center:",sum(side)); print("automatic cell / reference cell: median %.2f min %.2f"%(np.median(ratio),min(ratio))); print("6-voxel grid cell / reference cell: median %.2f min %.2f"%(np.median(n6),min(n6)),"share<1.2:",np.mean(np.array(n6)<1.2)); print("reference cells across the thinnest size: median",np.median(small),"min",min(small))
