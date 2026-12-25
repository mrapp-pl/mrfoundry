"""Candidate W: length of the ridge band of a border in wall thicknesses (2 x its pass). Also W with the metal beyond."""
from truth import *
def wallwidths(d,args,res,tol=.5):
    z,v,asc,ins,lk,sh,sp,pk=args; n=len(pk); diag=float(np.linalg.norm(sp)); strides=(sh[1]*sh[2],sh[2],1); U,Vv=[],[]
    for o in hs._HALF_OFFSETS:
        ot=lk[ins+int(np.dot(o,strides))]; at=np.flatnonzero((ot>=0)&(res[ot]!=res)); U.append(at); Vv.append(ot[at])
    u,w=np.concatenate(U),np.concatenate(Vv); E=np.zeros(n)
    if not u.size: return E
    key=np.minimum(res[u],res[w]).astype(np.int64)*n+np.maximum(res[u],res[w]); ht=np.minimum(v[u],v[w])
    for k in np.unique(key):
        q=key==k; vo=np.unique(np.r_[u[q],w[q]]); part=hs._components(ins[vo],sh); pu=part[np.searchsorted(vo,u[q])]
        top=np.full(part.max()+1,-np.inf); np.maximum.at(top,pu,ht[q])
        for c in range(part.max()+1):
            s=vo[(part==c)&(v[vo]>=top[c]-tol*diag)]
            if s.size<2 or top[c]<=tol*diag: continue
            X=np.array(np.unravel_index(ins[s],sh)).T*sp; far=X[np.linalg.norm(X-X[0],axis=1).argmax()]
            e=np.linalg.norm(X-far,axis=1).max()/(2*top[c])
            for zz in divmod(int(k),n): E[zz]=max(E[zz],e)
    return E
if __name__=="__main__":
    tag=os.environ.get("TAG","cal"); J=json.load(open(f"raw/scores_{tag}.json"))
    for n in J:
        c=getc(n); m=match(c); R=[]
        for d,j in zip(c["runs"],m):
            t=time.perf_counter(); e=wallwidths(d,args_of(d),d["res"].astype(np.int32)); R.append(e[j])
        J[n]["sc"]["W"]=np.array(R).T.tolist()
        for z,S in enumerate(J[n]["S"]): print("%-10s %d %s %4.1f/%4.1f | W %s"%(n,z,klass(S),100*S,100*J[n]["N"][z]," ".join("%.1f"%x for x in J[n]["sc"]["W"][z])),flush=True)
    json.dump(J,open(f"raw/scores_{tag}.json","w"))
