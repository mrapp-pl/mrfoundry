"""Candidate D: the ridge error of a tilted wall put on the same field."""
from truth import *; from dataclasses import replace; from split import split
WAVES=[(.07,.04,.05),(.19,-.13,.11),(-.31,.23,.37)]   # periods per voxel along the axes
def noisy(fl,k,amp=.5):
    g=fl.grid; i=np.indices(g.shape,sparse=True); f=sum(a*x for a,x in zip(k,i)); d=np.abs(f-np.round(f))*2   # 0..1
    v=np.asarray(fl.values_m); w=np.where(g.mask,np.maximum(v-amp*g.max_spacing_m*d,1e-3*np.minimum(v,g.max_spacing_m)),0.).astype(v.dtype)
    return replace(fl,values_m=w)
def scoreD(fl,rec):
    out=[]; pos=np.array([z["core"] for z in rec])
    for k in WAVES:
        try: a=hs.find_hot_spots(noisy(fl,k))
        except Exception as e: print("fail",repr(e)); out.append(np.full(len(rec),np.nan)); continue
        # the zone that holds the old peak: most of the core of the old zone
        out.append(a)
    return out
if __name__=="__main__":
    tag=os.environ.get("TAG","cal"); J=json.load(open(f"raw/scores_{tag}.json")); res={}
    for n in sys.argv[1:] or list(J):
        c=getc(n); m=match(c); vf,h,P=load(n); D=[]; tt=[]
        for d,j,p in zip(c["runs"],m,P):
            fl,R=field_of(vf,p,h); base=hs.find_hot_spots(fl); nz=len(base.hot_spots); V0=np.array([s.zone_volume_m3 for s in base.hot_spots]); row=[]
            for k in WAVES:
                t=time.perf_counter(); a=hs.find_hot_spots(noisy(fl,k)); tt.append((time.perf_counter()-t)/d["t"])
                # an old zone is the sum of the new zones whose peak lies in it (extra hot spots are not counted as change)
                V=np.zeros(nz)
                for s in a.hot_spots: V[base.zones[s.peak_index]-1]+=s.zone_volume_m3
                row.append(np.abs(V-V0)/V0)
            D.append(np.array(row)[:,j])
        D=np.array(D); res[n]=D.tolist()   # pose, wave, zone
        for z,S in enumerate(J[n]["S"]): print("%-10s %d %s %4.1f/%4.1f | D %s"%(n,z,klass(S),100*S,100*J[n]["N"][z]," ".join("/".join("%.0f"%(100*x) for x in q) for q in D[:,:,z])),"t %.1f"%np.median(tt),flush=True)
        json.dump(res,open(f"raw/noise_{tag}.json","w"))
