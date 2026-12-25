"""Author's castings with my split, my volumes, my matching (voxel overlap), against truth.py's own numbers."""
from kit import *; from new import match,sp; import castings as CA, truth as T
os.chdir("../rule")
for n in sys.argv[1:]:
    vf,h,_=CA.casting(n); rows={0:[],.5:[]}; vol={0:[],.5:[]}; tot=[]
    for p in CA.POSES10:
        fl,R=field_of(vf,p,h); X=centers(fl)[1]; vx=fl.grid.voxel_volume_m3*1e6
        for b in rows:
            a,_=run(fl,b); rows[b].append((a.zones,X,R,fl)); vol[b].append(np.bincount(a.zones[a.zones>0])[1:]*vx)
        tot.append(len(X)*vx)
    c=T.getc(n); m=T.match(c); A=T.volumes(c,m,[d["res"] for d in c["runs"]]); from split import split; F=T.volumes(c,m,[split(*T.args_of(d),below=.5) if "args" in d else d["res"] for d in c["runs"]])
    print(n,"h",h)
    for b,his in ((0,A),(.5,F)):
        q=match(rows[b]); V=np.array([np.asarray(v)[j] for v,j in zip(vol[b],q)]).T
        print("  %.1f mine %s | author %s | norm mine %s | same volumes %s"%(b," ".join("%.1f"%sp(x) for x in V)," ".join("%.1f"%(100*T.spread(x)) for x in his)," ".join("%.1f"%sp(x*vf[2]/np.array(tot)) for x in V),np.allclose(np.sort(V,0),np.sort(his,0),rtol=2e-3)),flush=True)
