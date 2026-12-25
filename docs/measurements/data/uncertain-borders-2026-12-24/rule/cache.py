"""Run castings in their poses and keep what the rules need. Refuses the held-out set without --held."""
from castings import *; import pickle
EXTRA={"crankB":(lambda:crankp(25,22,18,60,110,40,50,40),1.9),"crankC":(lambda:crankp(25,22,22,70,100,36,40,35),1.9)}
def load(n):
    if n in ISSUE or n in EXTRA:
        f,h={**ISSUE,**EXTRA}[n]; return mesh_mm(f()),h,POSES
    vf,h,_=casting(n); return vf,h,POSES10
def lookup_of(inside,shape):
    l=np.full(int(np.prod(shape)),-1,np.int32); l[inside]=np.arange(inside.size,dtype=np.int32); return l
def one(vf,p,h):
    fl,R=field_of(vf,p,h); a,k=analyze(fl); d=dict(rec=record(a,R),t=k["t"],pose=p,vox=fl.grid.voxel_volume_m3*1e6,surface=fl.reference.value,bodies=len(k["split"]))
    if k["split"]:
        (z,v,asc,ins,lk,sh,sp,pk),res=k["split"][0]; d["args"]=(z.astype(np.int16),v.astype(np.float64),asc.astype(np.int32),ins.astype(np.int64),sh,sp,pk); d["res"]=res.astype(np.int16)
    d["und"]=k["und"][0]; return d
def args_of(d):
    z,v,asc,ins,sh,sp,pk=d["args"]; return z.astype(np.int32),v,asc,ins,lookup_of(ins,sh),sh,sp,pk
if __name__=="__main__":
    ns=sys.argv[1:]; held="--held" in ns; ns=[n for n in ns if n!="--held"] or [*ISSUE,*EXTRA,*CAL]
    os.makedirs("cache",exist_ok=True)
    for n in ns:
        assert n not in HELD or held; t=time.time(); vf,h,P=load(n)
        ds=[one(vf,p,h) for p in P]; pickle.dump(dict(name=n,V=vf[2],h=h,diag=float(np.linalg.norm(np.ptp(vf[0],axis=0))),runs=ds),open(f"cache/{n}.pkl","wb"),4)
        print(n,"%.0fs"%(time.time()-t),[len(d["rec"]) for d in ds],flush=True)
