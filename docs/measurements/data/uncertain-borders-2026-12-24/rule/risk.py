"""Metal at stake behind borders that cross a wall (candidate B)."""
from truth import *
def stake(d,args,res,wide=6.0,tol=.5):
    """Per zone: volume draining to the thin stretches of its wide borders (its own and its neighbors'), over the zone volume;
    also the own part alone, and the longest band."""
    z,v,asc,ins,lk,sh,sp,pk=args; n=len(pk); diag=float(np.linalg.norm(sp)); t=tol*diag; strides=(sh[1]*sh[2],sh[2],1); U,Vv=[],[]
    for o in hs._HALF_OFFSETS:
        ot=lk[ins+int(np.dot(o,strides))]; at=np.flatnonzero((ot>=0)&(res[ot]!=res)); U.append(at); Vv.append(ot[at])
    u,w=np.concatenate(U),np.concatenate(Vv); E=np.zeros(n); M=np.zeros(ins.size,bool)
    key=np.minimum(res[u],res[w])*n+np.maximum(res[u],res[w]); ht=np.minimum(v[u],v[w])
    for k in np.unique(key):
        q=key==k; vo=np.unique(np.r_[u[q],w[q]]); part=hs._components(ins[vo],sh); pu=part[np.searchsorted(vo,u[q])]
        top=np.full(part.max()+1,-np.inf); np.maximum.at(top,pu,ht[q])
        for c in range(part.max()+1):
            s=vo[(part==c)&(v[vo]>=top[c]-t)]
            if s.size<2: continue
            X=np.array(np.unravel_index(ins[s],sh)).T*sp; far=X[np.linalg.norm(X-X[0],axis=1).argmax()]
            e=np.linalg.norm(X-far,axis=1).max()/diag
            for zz in divmod(int(k),n): E[zz]=max(E[zz],e)
            if e>=wide:
                st=np.flatnonzero((v>=top[c]-t)&(v<=top[c]+t)); lab=hs._components(ins[st],sh); hit=np.unique(lab[np.isin(st,s)]); M[st[np.isin(lab,hit)]]=True
    V=np.bincount(res,minlength=n).astype(float); own=np.zeros(n); allm=np.zeros(n)
    if M.any():
        st=np.flatnonzero(M); lab=hs._components(ins[st],sh); of=np.full(ins.size,-1); of[st]=lab
        j=np.where(M,np.arange(ins.size),asc)
        while not np.array_equal(f:=j[j],j): j=f
        g=of[j]; ok=g>=0; C=np.zeros((lab.max()+1,n)); np.add.at(C,(g[ok],res[ok]),1)
        for c in C:
            on=c>0; allm[on]+=c.sum(); own+=c
    return own/V,allm/V,E
if __name__=="__main__":
    tag=os.environ.get("TAG","cal"); J=json.load(open(f"raw/scores_{tag}.json"))
    for n in J:
        c=getc(n); m=match(c); T=[]; R=[]
        for d,j in zip(c["runs"],m):
            t=time.perf_counter(); o,a,e=stake(d,args_of(d),d["res"].astype(np.int32)) if "args" in d else (np.zeros(len(j)),)*3; T.append((time.perf_counter()-t)/d["t"]); R.append((o[j],a[j]))
        J[n]["sc"]["own"]=np.array([r[0] for r in R]).T.tolist(); J[n]["sc"]["stake"]=np.array([r[1] for r in R]).T.tolist(); J[n]["time"]=T
        for z,S in enumerate(J[n]["S"]): print("%-10s %d %s %4.1f/%4.1f | own %s | stake %s"%(n,z,klass(S),100*S,100*J[n]["N"][z]," ".join("%.0f"%(100*x) for x in J[n]["sc"]["own"][z])," ".join("%.0f"%(100*x) for x in J[n]["sc"]["stake"][z])),"t %.2f"%np.median(T),flush=True)
    json.dump(J,open(f"raw/scores_{tag}.json","w"))
