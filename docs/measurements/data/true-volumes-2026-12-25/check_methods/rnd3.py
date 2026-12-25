from a import *
from extra import StepR
rng=np.random.default_rng(77); CR={}
for i,c in draw(SEED+1,NR): CR[i]=(float(np.exp(rng.uniform(math.log(1.2),math.log(8)))),[tuple(rng.uniform(0,1,2)) for _ in range(4)],c)
rr={r["i"]:r for r in ro}; t0=time.time(); w=[]
for i,(R,sh,c) in CR.items():
    r=rr[i]; b=[own.radial1(c,R,r["ms"],n) for n in ((20,40) if i in (0,5,16) else (20,))]; w.append(r["b"]/b[-1]-1)
    if i%8==0 or len(b)>1: print("round",i,"R %.2f"%R,"ref %.3f"%r["b"],"own",[round(x,3) for x in b],flush=True)
print("round ref/own-1: max |.| %.4f"%max(map(abs,w)),"%.0fs"%(time.time()-t0),flush=True)
for i in (16,34,0):   # own implementation of s, v3 (whole conductance) and v3r (resistance only)
    R,shs,c=CR[i]; r=rr[i]; sh=shs[0]; n=2*math.ceil(R)+1+2*r["ms"]; x=np.arange(n)+.5-n/2-sh[0]+.5; y=np.arange(n)+.5-n/2-sh[1]+.5; a=np.where(x[:,None]**2+y[None,:]**2<R*R,0,1).ravel(); dx=c["dx"]
    V,l,_=own.tensor([np.arange(n+1)*dx]*2,dx); wall=a[l[0]]!=a[l[1]]; f=2*math.pi*R/wall.sum(); vt=np.where(a==0,math.pi*R*R*dx**3/(a==0).sum(),V); M=[a==0]
    A=np.where(wall,f*l[2],l[2]); print("round",i,"R %.2f"%R,"area factor %.3f"%f,"own s %.2f v3 %.2f v3r %.2f"%(own.solve(c,a,V,*l,M,.5)[0][0],own.solve(c,a,vt,l[0],l[1],A,l[3],l[4],M,.5)[0][0],own.solve(c,a,vt,*l,M,.5,Rf=np.where(wall,1/f,0.))[0][0]),"theirs",[round(r[k][0],2) for k in("s","v3","v3r")],"true %.2f"%r["b"],flush=True)
C3=dict(draw(SEED+2,60)); d3={r["i"]:r for r in join(load("fresh_3d_*.jsonl"),all_("extra_3d.jsonl"))}
for i in (4,12,1):
    r=d3[i]; c=C3[i]; print("3D",i,"ref4",f2(r["b"]),end=" ",flush=True)
    for f in (4,8):
        if time.time()-t0>900 and f>4: break
        t1=time.time(); print("own f%d"%f,f2(own.block3(c,r["g"],r["ms"],f)),"%.0fs"%(time.time()-t1),end=" ",flush=True)
    a=box3(*r["g"],r["ms"],1,2)
    if "v4" in r: print("own-step v4",f2(own.graph(c,a,moved3(a,r["g"],r["ms"],2))),"theirs",f2(r["v4"][2]),end=" ")
    print("s",f2(own.graph(c,a,Graph(np.ones(a.size),links3(a)))),"theirs",f2(r["s"][2]),flush=True)
