import pickle
from kit import *; from mine import *; import split as SP
from scipy import ndimage; from scipy.optimize import linear_sum_assignment
B=(0,.25,.5,1.)
def deficit(z,v,ins,sh,pk,diag):
    """per voxel: (widest way to another peak) - (widest way to its own), in diagonals, resolution .1"""
    n=len(pk); W=np.full((n,ins.size),-np.inf); st=np.ones((3,3,3))
    for lev in np.arange(0,v[pk].max()+.1*diag,.1*diag):
        m=np.zeros(sh,bool); m.reshape(-1)[ins]=v>=lev; l=ndimage.label(m,st)[0].reshape(-1)[ins]
        for k,p in enumerate(pk):
            if l[p]>0: W[k,l==l[p]]=lev
    own=W[z,np.arange(ins.size)]; O=W.copy(); O[z,np.arange(ins.size)]=-np.inf
    return (O.max(0)-own)/diag
def match(rows):
    """rows: per pose (zones, centers, R, field) -> per pose column order against pose 0, or None"""
    z0,X0,R0,_=rows[0]; out=[]
    for z,X,R,fl in rows:
        if z.max()!=z0.max(): out.append(None); continue
        i,j=linear_sum_assignment(-overlap(z0[z0>0],X0,R0,fl,z,R)); out.append(j)
    return out
def sp(v): return 100*(max(v)-min(v))/float(np.median(v))
if __name__=="__main__":
    names=sys.argv[1:] or list(C); out={}
    for n in names:
        f,h,kind,dims=C[n]; vf=mesh_mm(f()); t0=time.time(); R_={b:dict(rows=[],vol=[],tot=[],pieces=0,neck=0,def5=[],def1=[],w=[]) for b in B}
        for p in P8:
            fl,R=field_of(vf,p,h)
            if n=="bare": fl=distance_field_m(fl.grid)
            base=None
            for b in B:
                a,k=run(fl,b); X=centers(fl)[1]; r=R_[b]; vx=fl.grid.voxel_volume_m3*1e6; cnt=np.bincount(a.zones[a.zones>0])[1:]
                r["rows"].append((a.zones,X,R,fl)); r["vol"].append(cnt*vx); r["tot"].append(cnt.sum()*vx); r["pieces"]=max(r["pieces"],max(pieces(a.zones)))
                key=[(c.zone_a,c.zone_b,c.neck_radius_m) for c in a.connections]
                if b==0: base=key
                r["neck"]+=key!=base
                if b in(0,.5) and len(k)==1:
                    A=k[0]; z=a.zones.reshape(-1)[fl.grid.mask.reshape(-1)]-1; d=deficit(z,A[1],A[3],A[5],A[7],float(np.linalg.norm(A[6]))); r["def5"].append(100*np.mean(d>.55)); r["def1"].append(100*np.mean(d>1.05))
                    if b==.5: assert (SP.split(*A,below=.5)==z).all(),"split.py differs from the patched module"
                    else: assert (SP.split(*A,below=0)==z).all()
        o=dict(h=h,kind=kind,dims=dims,V=vf[2]); print("==",n,"h=%.3f"%h,dims,"%.0fs"%(time.time()-t0))
        for b in B:
            r=R_[b]; m=match(r["rows"]); ok=[i for i,j in enumerate(m) if j is not None]
            V=np.array([np.asarray(r["vol"][i])[m[i]] for i in ok]).T; N=V*vf[2]/np.array([r["tot"][i] for i in ok]); S=[sp(x) for x in V]; Sn=[sp(x) for x in N]
            e=None
            if kind=="eq": e=100*max(abs(x/sum(x)*len(x)-1).max() for x in r["vol"])   # each pose against its own equal share
            o[b]=dict(S=S,Sn=Sn,V=V.tolist(),err=e,pieces=r["pieces"],neck=r["neck"],d5=r["def5"],d1=r["def1"],nz=[len(x) for x in r["vol"]])
            print("  %.2f S %s norm %s | eq err %s | pieces %d necks changed %d | wider way elsewhere >.5g %.1f%% >1g %.1f%%%s"%(b," ".join("%.0f"%x for x in S)," ".join("%.0f"%x for x in Sn),"-" if e is None else "%.0f%%"%e,r["pieces"],r["neck"],max(r["def5"] or [-1]),max(r["def1"] or [-1]),"" if len(ok)==len(P8) else " zones vary %s"%o[b]["nz"]),flush=True)
        out[n]=o; json.dump(out,open("new_%s.json"%("all" if len(sys.argv)==1 else names[0]),"w"),default=float)
