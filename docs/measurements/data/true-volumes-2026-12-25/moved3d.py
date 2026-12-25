"""Study #2480: v4 (walls of the surface voxels at their true position) for the 3D blocks of extra.py."""
from extra import *
def lines(n,walls):   # voxel lines, each wall (cells before it -> true position) moved
    x=np.arange(n+1.)
    for k,t in walls: x[k]=t
    assert (np.diff(x)>.49).all(),walls; return x
def moved3(a,q,ms,off):
    cw,cd,ch,rw,rd,rh=[v/4 for v in q]; nx,ny,nz=a.shape; y0=ms+off/4; n=np.arange(a.size).reshape(a.shape)
    c,r=a==1,a==3; jc,jr=np.flatnonzero(c.any((0,2))),np.flatnonzero(r.any((0,2)))
    Y=lines(ny,[(jc[0],y0),(jr[0],y0+ch),(jr[-1]+1,y0+ch+rh)]); wy=np.diff(Y); X,Z=[],[]
    for j in range(ny):
        l=a[:,j]!=2; own=(cw,cd) if j in jc else (rw,rd) if j in jr else None
        X.append(lines(nx,[] if own is None else [(int(l.any(1).sum()),own[0])])); Z.append(lines(nz,[] if own is None else [(int(l.any(0).sum()),own[1])]))
    wx=np.array([np.diff(x) for x in X]).T; wz=np.array([np.diff(z) for z in Z]); vol=(wx[:,:,None]*wy[None,:,None]*wz[None]); V=np.broadcast_to
    wX,wY,wZ=(V(w,a.shape) for w in (wx[:,:,None],wy[None,:,None],wz[None]))
    lx=[n[:-1].ravel(),n[1:].ravel(),(wY*wZ)[:-1].ravel(),wX[:-1].ravel(),wX[1:].ravel()]; lz=[n[:,:,:-1].ravel(),n[:,:,1:].ravel(),(wY*wX)[:,:,:-1].ravel(),wZ[:,:,:-1].ravel(),wZ[:,:,1:].ravel()]
    ly=[[] for _ in range(5)]
    def overlap(p,s):
        o=np.minimum(p[1:,None],s[None,1:])-np.maximum(p[:-1,None],s[None,:-1]); i,k=np.nonzero(o>1e-12); return i,k,o[i,k]
    for j in range(ny-1):
        i,i2,ox=overlap(X[j],X[j+1]); k,k2,oz=overlap(Z[j],Z[j+1])
        for lst,v in zip(ly,(n[i[:,None],j,k[None]],n[i2[:,None],j+1,k2[None]],ox[:,None]*oz[None],V(wy[j],(i.size,k.size)),V(wy[j+1],(i.size,k.size)))): lst.append(np.ravel(v))
    return Graph(vol.ravel(),[lx,[np.concatenate(v) for v in ly],lz])
def true_(q):
    cw,cd,ch,rw,rd,rh=q; o=min(rw,cw)*min(rd,cd); return {1:cw*cd*ch/64,3:rw*rd*rh/64},{(1,2):((cw+cd)*ch+2*cw*cd-o)/16,(2,3):((rw+rd)*rh+2*rw*rd-o)/16,(1,3):o/16}
if __name__=="__main__":
    src=load("fresh_3d_*.jsonl"); done=set(json.loads(l)["i"] for l in open("extra_3d.jsonl")) if os.path.exists("extra_3d.jsonl") else set()
    for i,c in draw(SEED+2,60):
        if i not in src or i in done: continue
        r=src[i]; q=r["g"]; t0=time.time(); rec=dict(i=i,v4=[])
        for o in range(4):
            a=box3(*q,r["ms"],1,o); g=moved3(a,q,r["ms"],o); f=a.ravel(); tv,ta=true_(q); assert abs(g.vol.sum()-a.size)<1e-6
            for b in tv: assert abs(g.vol[f==b].sum()-tv[b])<1e-9
            for p in ta: assert abs(sum(l[2][(np.minimum(f[l[0]],f[l[1]])==p[0])&(np.maximum(f[l[0]],f[l[1]])==p[1])].sum() for l in g.links)-ta[p])<1e-9,(p,)
            rec["v4"].append(run3(a,c,g,sym=(Side.X_MIN,Side.Z_MIN)))
        open("extra_3d.jsonl","a").write(json.dumps(rec)+"\n"); print(i,round(time.time()-t0,1),flush=True)
