"""Scores of every zone in every run. Changed volume counts metal lost and gained, as a share of the zone."""
from truth import *; from split import split
def changed(a,b,n):
    ne=a!=b; c=np.bincount(a[ne],minlength=n)+np.bincount(b[ne],minlength=n); return c/np.bincount(a,minlength=n)
def bands(d,args,res):
    """Per zone: the largest length, in diagonals, of the ridge band of one of its borders; and the volume share at risk behind wide borders."""
    z,v,asc,ins,lk,sh,sp,pk=args; n=len(pk); diag=float(np.linalg.norm(sp)); strides=(sh[1]*sh[2],sh[2],1); U,Vv=[],[]
    for o in hs._HALF_OFFSETS:
        ot=lk[ins+int(np.dot(o,strides))]; at=np.flatnonzero((ot>=0)&(res[ot]!=res)); U.append(at); Vv.append(ot[at])
    u,w=np.concatenate(U),np.concatenate(Vv); E=np.zeros(n)
    if not u.size: return E
    key=np.minimum(res[u],res[w])*n+np.maximum(res[u],res[w]); ht=np.minimum(v[u],v[w])
    for k in np.unique(key):
        q=key==k; vo=np.unique(np.r_[u[q],w[q]]); part=hs._components(ins[vo],sh)
        pu=part[np.searchsorted(vo,u[q])]; top=np.full(part.max()+1,-np.inf); np.maximum.at(top,pu,ht[q])
        for c in range(part.max()+1):
            s=vo[(part==c)&(v[vo]>=top[c]-.5*diag)]
            if s.size<2: continue
            X=np.array(np.unravel_index(ins[s],sh)).T*sp; lo=np.linalg.norm(X-X[0],axis=1); far=X[lo.argmax()]
            e=np.linalg.norm(X-far,axis=1).max()/diag
            for zz in divmod(int(k),n): E[zz]=max(E[zz],e)
    return E
def scores(d):
    n=len(d["rec"]); 
    if "args" not in d: return {}
    a=args_of(d); r=d["res"].astype(np.int32); o={}
    alts={"below.25":dict(below=.25),"below.5":dict(below=.5),"below1":dict(below=1.),"above0":dict(above=.25),"above1":dict(above=.75),"tol.25":dict(tol=.25),"tol.75":dict(tol=.75)}
    for k,kw in alts.items(): o[k]=changed(r,split(*a,**kw),n)
    o["band"]=bands(d,a,r); o["present"]=np.array([z["warn"] or 0 for z in d["rec"]])
    o["first"]=changed(r,a[0],n)
    return o
if __name__=="__main__":
    out={}
    for n in sys.argv[1:] or [*ISSUE,*EXTRA,*CAL]:
        c=getc(n); m=match(c)
        if m is None or len(m[0])==1: continue
        A=volumes(c,m,[d["res"] for d in c["runs"]]); S=[spread(x) for x in A]; N=[spread(x) for x in norm(c,A)]
        sc=[scores(d) for d in c["runs"]]; out[n]=dict(S=S,N=N,sc={k:np.array([s[k][j] for s,j in zip(sc,m)]).T.tolist() for k in sc[0]})
        for z in range(len(S)):
            g=out[n]["sc"]; print("%-10s %d %s %4.1f/%4.1f"%(n,z,klass(S[z]),100*S[z],100*N[z])," | ".join("%s %s"%(k," ".join("%.0f"%(x*(1 if k=="band" else 100)) for x in g[k][z])) for k in("below.5","band","above0","tol.75")),flush=True)
    json.dump(out,open("raw/scores_%s.json"%os.environ.get("TAG","cal"),"w"))
