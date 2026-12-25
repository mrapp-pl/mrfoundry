import numpy as np, ctypes as C, math, os
L=C.CDLL(os.path.join(os.path.dirname(os.path.abspath(__file__)),"libown.so")); L.run.restype=C.c_long
def P(a,t=np.float64): a=np.ascontiguousarray(a,t); return a
def tables(M,T0=300.,n=20001):
    t=np.union1d(np.linspace(M.temperature_k[0],M.temperature_k[-1],40001),[x for x in (M.solidus_k,M.liquidus_k) if x==x]); c=np.interp(t,M.temperature_k,M.specific_heat_j_per_kg_k); k=np.interp(t,M.temperature_k,M.conductivity_w_per_m_k)
    cum=lambda y:np.r_[0,np.cumsum((y[1:]+y[:-1])/2*np.diff(t))]; H=cum(c); hs=None
    if M.latent_heat_j_per_kg: H=H+M.latent_heat_j_per_kg*np.clip((t-M.solidus_k)/(M.liquidus_k-M.solidus_k),0,1)
    H=H*M.density_kg_per_m3; g=np.linspace(0,H[-1],n); T=np.interp(g,H,t)
    return dict(dh=g[1],T=T,Q=np.interp(T,t,cum(k)),Hp=H[-1],hs=float(np.interp(M.solidus_k,t,H)) if M.latent_heat_j_per_kg else 0.,cmin=c.min()*M.density_kg_per_m3,kmax=k.max(),k=k,t=t)
def solve(c,mat,vol,I,J,A,di,dj,bodies,frac=.8,tmax=1e7,Rf=None):
    """mat 0/1; bodies: list of masks; contact 1/h between unlike materials"""
    m,s=tables(c["metal"]),tables(c["sand"]); r=0. if math.isinf(c["h"]) else 1/c["h"]; mat=P(mat,np.int32); I,J=P(I,np.int32),P(J,np.int32); n=mat.size
    km,ks=[np.interp(np.linspace(300,c["pour"],4001),x["t"],x["k"]) for x in (m,s)]; R=np.where(mat[I]!=mat[J],r,0.) if Rf is None else Rf*r
    kx=np.where(mat==0,m["kmax"],s["kmax"]); cx=np.where(mat==0,m["cmin"],s["cmin"]); G=A/(di/kx[I]+R+dj/kx[J]); dt=frac*float((vol*cx/(np.bincount(I,G,n)+np.bincount(J,G,n))).min())
    H=np.where(mat==0,m["Hp"],0.); ts=np.full(n,-1.); p=lambda a:a.ctypes.data_as(C.c_void_p); arr=[P(x) for x in (vol,A,di,dj,R)]
    h0,dh=np.zeros(2),np.array([m["dh"],s["dh"]]); d=C.c_double
    st=L.run(C.c_long(n),C.c_long(I.size),p(mat),p(arr[0]),p(H),p(I),p(J),p(arr[1]),p(arr[2]),p(arr[3]),p(arr[4]),p(h0),p(dh),p(m["T"]),p(m["Q"]),p(s["T"]),p(s["Q"]),m["T"].size,d(300.),d((c["pour"]-300)/4000),p(km),p(ks),4001,d(m["hs"]),d(dt),C.c_long(int(tmax/dt)),p(ts),C.c_long(int((mat==0).sum())))
    assert st>0; return [float(ts[b].max()) for b in bodies],st
def tensor(edges,D=1.):   # links of a rectilinear grid, edges in m per axis
    w=[np.diff(e) for e in edges]; sh=tuple(len(x) for x in w); n=np.arange(np.prod(sh)).reshape(sh); W=[np.broadcast_to(x.reshape([-1 if a==k else 1 for a in range(len(w))]),sh) for k,x in enumerate(w)]
    V=np.prod(W,0)*D; o=[[] for _ in range(5)]
    for k in range(len(w)):
        lo=tuple(slice(None,-1) if a==k else slice(None) for a in range(len(w))); hi=tuple(slice(1,None) if a==k else slice(None) for a in range(len(w)))
        for q,v in zip(o,(n[lo],n[hi],(V/W[k])[lo],W[k][lo]/2,W[k][hi]/2)): q.append(v.ravel())
    return V.ravel(),[np.concatenate(q) for q in o],sh
def graded(a,b,h,up,cap=1.):   # from a to b, first step h, growing
    e=[0.];s=h
    while e[-1]<abs(b-a): e.append(e[-1]+s); s=min(s*up,cap)
    e=np.array(e)*abs(b-a)/e[-1]; return a+np.sign(b-a)*e
def axis(lo,m0,m1,hi,f,up=1.06):   # voxels: uniform 1/f in [m0-.5,m1+.5], graded outside
    a=max(lo,m0-.5); b=min(hi,m1+.5); mid=np.linspace(a,b,round((b-a)*f)+1); L_=graded(a,lo,1/f,up)[::-1] if a>lo else np.array([a]); R_=graded(b,hi,1/f,up) if b<hi else np.array([b])
    return np.r_[L_[:-1],mid,R_[1:]]
def block2(c,ms,f):
    cw,ch,nw,nh,rw,rh=[v/4 for v in c["g"]]; nx=math.ceil(max(cw,rw))+ms; ny=math.ceil(ch+nh+rh)+1+2*ms
    x=axis(0,0,max(cw,rw),nx,f); y=axis(0,ms,ms+ch+nh+rh,ny,f); V,l,sh=tensor([x*c["dx"],y*c["dx"]],c["dx"]); X=((x[1:]+x[:-1])/2)[:,None]; Y=((y[1:]+y[:-1])/2)[None]-ms
    k=((X<cw)&(Y>0)&(Y<ch)).ravel(); q=(((X<nw)&(Y>ch)&(Y<ch+nh))|((X<rw)&(Y>ch+nh)&(Y<ch+nh+rh))).ravel(); assert abs(V[k].sum()/c["dx"]**3-cw*ch)<1e-9 and abs(V[q].sum()/c["dx"]**3-nw*nh-rw*rh)<1e-9
    return solve(c,np.where(k|q,0,1),V,*l,[k,q])[0]
def block3(c,q,ms,f):
    cw,cd,ch,rw,rd,rh=[v/4 for v in q]; nx=math.ceil(max(cw,rw))+ms; nz=math.ceil(max(cd,rd))+ms; ny=math.ceil(ch+rh)+1+2*ms
    e=[axis(0,0,max(cw,rw),nx,f,1.15),axis(0,ms,ms+ch+rh,ny,f,1.15),axis(0,0,max(cd,rd),nz,f,1.15)]; V,l,sh=tensor([x*c["dx"] for x in e]); X,Y,Z=np.meshgrid(*[(x[1:]+x[:-1])/2 for x in e],indexing="ij"); Y=Y-ms
    k=((X<cw)&(Z<cd)&(Y>0)&(Y<ch)).ravel(); r=((X<rw)&(Z<rd)&(Y>ch)&(Y<ch+rh)).ravel(); assert abs(V[k].sum()/c["dx"]**3-cw*cd*ch)<1e-9 and abs(V[r].sum()/c["dx"]**3-rw*rd*rh)<1e-9
    return solve(c,np.where(k|r,0,1),V,*l,[k,r])[0]
def radial1(c,R,ms,n):
    dx=c["dx"]; r=np.r_[np.linspace(0,R,n+1),graded(R,R+ms,R/n,1.05,.3)[1:]]*dx; V=math.pi*np.diff(r**2); w=np.diff(r); N=V.size; I=np.arange(N-1); mat=np.where((r[1:]+r[:-1])/2<R*dx,0,1)
    return solve(c,mat,V,I,I+1,2*math.pi*r[1:-1],w[:-1]/2,w[1:]/2,[mat==0])[0][0]
def graph(c,ids,g):   # the study's Graph with my stepping
    ids=ids.ravel(); dx=c["dx"]; cat=[np.concatenate([l[k] for l in g.links]) for k in range(5)]
    return solve(c,np.where(ids==2,1,0),g.vol*dx**3,cat[0],cat[1],cat[2]*dx*dx,cat[3]*dx/2,cat[4]*dx/2,[ids==1,ids==3],frac=.5)[0]
