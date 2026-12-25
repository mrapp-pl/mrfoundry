from variants import *
src={json.loads(l)["i"]:json.loads(l) for l in open(D/"reg_off.jsonl")}
for i,c in materials():
    if i not in (0,5,23,33): continue
    r=src[i]; ms=r["ms"]
    for o in range(4):
        a=a4.ids(c["g"],ms,1,o)[:,:,0]; g=moved(a,c["g"],o,ms); tv,tw=body(c["g"],o,ms); f=a.ravel()
        assert abs(g.vol.sum()-a.size)<1e-9
        for b in (1,3): assert abs(g.vol[f==b].sum()-tv[b])<1e-9,(i,o,b,g.vol[f==b].sum(),tv)
        for ax,l in enumerate(g.links):
            lo,hi=np.minimum(f[l[0]],f[l[1]]),np.maximum(f[l[0]],f[l[1]])
            for p in ((1,2),(2,3),(1,3)): 
                s=l[2][(lo==p[0])&(hi==p[1])].sum(); assert abs(s-tw[ax].get(p,0))<1e-9,(i,o,ax,p,s,tw)
    a=a4.ids(c["g"],ms,1,0); t0=time.time(); print(i,"A4",r["s"][0][:2],"native",run(a,c,None)[0],"graph",run(a,c,VARIANTS["v1g"](a[:,:,0],c["g"],0,ms))[0],"%.1f s"%(time.time()-t0),flush=True)
