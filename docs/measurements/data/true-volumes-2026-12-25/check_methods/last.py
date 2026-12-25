from a import *
own8={int(l.split()[1]):float(l.split()[5]) for f in glob.glob(HERE+"/ref?.txt")+glob.glob(HERE+"/more0.txt") for l in open(f) if l.startswith("R")}
rs=[r for r in fb if r["i"] in own8]; print("cases with own ref",len(rs),"median |ref4-own8| %.2f max %.2f"%(np.median([abs(m(r["b"])-own8[r["i"]]) for r in rs]),max(abs(m(r["b"])-own8[r["i"]]) for r in rs)))
for k in("s","v3","v3r","v4"):
    a=np.array([[abs(m(x)-m(r["b"])) for x in r[k]] for r in rs]); b=np.array([[abs(m(x)-own8[r["i"]]) for x in r[k]] for r in rs]); print(k,"median err vs ref4 %.2f, vs own8 %.2f; p90 %.2f %.2f"%(np.median(a),np.median(b),np.percentile(a,90),np.percentile(b,90)),"wrong later cases (own8<-1)",[r["i"] for r in rs if own8[r["i"]]<-1 and any(m(x)>0 for x in r[k])])
# subsets
def E(rs_,k,o): return abs(m(rs_[k][o])-m(rs_["b"]))
S={"casting volume fits <2%":[], "both bodies fit <5%":[], "casting off >=5%":[]}
for r in fb:
    g=C[r["i"]]["g"]; tv,_=body(g,0,0)
    for o in range(4):
        a=a4.ids(g,r["ms"],1,o); va,vr=[100*((a==b).sum()/tv[b]-1) for b in(1,3)]
        if abs(va)<2: S["casting volume fits <2%"].append((r,o))
        if max(abs(va),abs(vr))<5: S["both bodies fit <5%"].append((r,o))
        if abs(va)>=5: S["casting off >=5%"].append((r,o))
for n,q in S.items(): print(n,"runs",len(q),"cases",len({r["i"] for r,_ in q}),{k:"%.2f"%np.median([E(r,k,o) for r,o in q]) for k in("s","v3","v3r","v4")})
for nm,f in(("thinnest full width >=4 voxels",lambda g:min(2*g[0],2*g[2],2*g[4],g[1],g[5])>=16),("thinner",lambda g:min(2*g[0],2*g[2],2*g[4],g[1],g[5])<16)):
    q=[r for r in fb if f(C[r["i"]]["g"])]; print(nm,len(q),{k:"%.2f"%np.median([E(r,k,o) for r in q for o in range(4)]) for k in("s","v3","v3r","v4")})
R=np.array([r["v4_dt"]/r["v1g_dt"] for r in old]); print("v4 step / voxel step median %.2f min %.2f"%(np.median(R),R.min()))
rng=np.random.default_rng(3); ea,eb=[np.array([[abs(m(x)-m(r["b"])) for x in r[k]] for r in fb]) for k in("ts","tv3")]
d=[np.percentile(ea[k],90)-np.percentile(eb[k],90) for k in(rng.integers(0,93,93) for _ in range(3000))]; print("turned p90 diff ts-tv3 CI",np.percentile(d,[2.5,97.5]).round(1))
print("v2 in 2D fresh present:",any("v2" in r for r in fb))
