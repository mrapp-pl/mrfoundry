"""Invented castings, 18 families x 3, random sizes, fixed seed; split into calibration and held-out."""
from issue import *; from scan import crankp
X,Y,Z=(1,0,0),(0,1,0),(0,0,1)
def cube(c,a): return box(c,(a,a,a))
def make(fam,r):
    """Returns shape, thinnest wall, text."""
    u=lambda a,b: float(np.round(r.uniform(a,b),1)); w=u(12,24); a=w*u(2,2.8); b=a if r.random()<.5 else a*u(.8,1); L=u(4,9)*w
    if fam=="bar": return fuse(cube((0,0,0),a),cube((L+a,0,0),b),box((L/2+a/2,0,0),(L+a,w,w))),w
    if fam=="taper":
        q=u(1.05,1.6); return fuse(cyl((-a,0,0),X,a/2,a+1),cone((0,0,0),X,w/2,w*q/2,L),cyl((L-1,0,0),X,a*q/2,a*q)),w
    if fam=="step":
        q=u(1.05,1.4); f=u(.3,.7); return fuse(cube((-a/2,0,0),a),box((f*L/2,0,0),(f*L+2,w,w)),box(((1+f)*L/2,0,0),((1-f)*L+2,w*q,w*q)),cube((L+a*q/2,0,0),a*q)),w
    if fam=="tee":
        M=u(3,7)*w; return fuse(box((0,0,0),(2*L,w,w)),box((0,M/2,0),(w,M,w)),cube((-L,0,0),a),cube((L,0,0),b),cube((0,M,0),a)),w
    if fam=="ell":
        M=u(3,7)*w; return fuse(box((L/2,0,0),(L+w,w,w)),box((0,M/2,0),(w,M+w,w)),cube((L,0,0),a),cube((0,M,0),b)),w
    if fam=="cross":
        q=u(1,1.2); return fuse(box((0,0,0),(2*L,w,w)),box((0,0,0),(w*q,2*L*.8,w*q)),*[cube(c,a*q) for c in((L,0,0),(-L,0,0),(0,.8*L,0),(0,-.8*L,0))]),w
    if fam=="ring":
        R=u(4,6)*w; n=int(r.integers(2,5)); s=[cut(cyl((0,0,0),Z,R+w/2*u(1,2),w),cyl((0,0,-1),Z,R-w/2*u(1,2),w+2))]
        return fuse(s[0],*[cyl((R*np.cos(2*np.pi*i/n),R*np.sin(2*np.pi*i/n),-w/2),Z,a/2,w*2) for i in range(n)]),w
    t=u(7,12)
    if fam=="plate":
        n=int(r.integers(2,5)); A,B=u(130,220),u(90,150); pos=[(-.3,-.25),(.3,.2),(-.25,.27),(.28,-.28)][:n]; k=u(2.6,3.4)
        return fuse(box((0,0,t/2),(A,B,t)),*[cyl((x*A,y*B,0),Z,k*t/2*(1 if i else u(1,1.2)),k*t) for i,(x,y) in enumerate(pos)]),t
    if fam=="wideplate":
        H=t*u(3,7); a=max(t*u(2.4,3.2),0); return fuse(box((0,0,0),(L,H,t)),box((-L/2-a/2+1,0,0),(a,max(H,a),a)),box((L/2+a/2-1,0,0),(a*u(1,1.15),max(H,a),a))),t
    if fam=="ribbed":
        A=u(140,220);k=t*u(2.8,3.4); return fuse(box((0,0,t/2),(A,k*2,t)),box((0,0,t+15),(A,t*u(1,1.15),32)),cube((-A/2,0,k/2),k),cube((A/2,0,k/2),k)),t
    if fam=="swell":
        q=u(1.05,1.3); return fuse(cube((0,0,0),a),cube((L+a,0,0),b),box((L/2+a/2,0,0),(L+a,w,w)),box((L/2+a/2,0,0),(w*u(1,2),w*q,w*q))),w
    if fam=="wheel":
        R=u(70,110); rr=t*u(1.7,2.4); hh=t*u(3,5); hb=t*u(2,2.6); ri=u(10,18)
        return cut(fuse(cut(cyl((0,0,-hh/2),Z,R,hh),cyl((0,0,-hh),Z,R-rr,2*hh)),cyl((0,0,-t/2),Z,R-rr/2,t),cyl((0,0,-hh*.6),Z,ri+hb,hh*1.2)),cyl((0,0,-hh),Z,ri,2*hh)),t
    if fam=="crank":
        rj=u(20,28); rp=rj*u(.85,1); tw=rj*u(.6,.95); return crankp(rj,rp,tw,rj*2*u(1.1,1.4),rj*u(3.8,4.6),rj*u(1.3,1.8),rj*u(1.5,2.1),rj*u(1.3,1.7)),tw
    if fam=="tray":
        A,B,H=u(120,190),u(110,160),u(25,60); k=t*u(2.6,3.4); s=[box((0,0,t/2),(A,B,t)),box((A/2-t/2,0,H/2),(t,B,H)),box((t/2-A/2,0,H/2),(t,B,H)),box((0,B/2-t/2,H/2),(A,t,H)),box((0,t/2-B/2,H/2),(A,t,H))]
        return fuse(*s,*[box((i*.29*A,j*.28*B,k/2),(k,k,k)) for i in(1,-1) for j in(1,-1)][:int(r.integers(2,5))+5]),t
    if fam=="pipe":
        ri=u(14,24); ro=ri+t; f=t*u(2.2,2.8); LL=u(80,150)
        return cut(fuse(cyl((0,0,0),Z,ro,LL),cyl((0,0,0),Z,ro+f,f),cyl((0,0,LL-f*1.1),Z,ro+f,f*1.1)),cyl((0,0,-1),Z,ri,LL+2)),t
    if fam=="shaft":
        q=u(1,1.3); return fuse(cyl((0,0,0),X,w/2,L*2),cyl((L*2-1,0,0),X,w*q/2,L),*[cyl((x,0,0),X,k,w*1.6) for x,k in((0,a/2),(L,b/2*1.1),(L*2.2,a/2*q),(L*3-w*1.6,a/2*q))]),w
    if fam=="bracket":
        A=u(90,150); D=u(60,100); k=t*u(2.6,3.2); return fuse(box((A/2,0,t/2),(A,D,t)),box((t/2,0,A*.4),(t,D,A*.8)),cyl((A*.7,0,0),Z,k/2*1.1,k),cyl((0,0,A*.55),X,k/2*1.1,k)),t
    if fam=="twobars":
        q=u(1,1.15); g=a*1.1; return fuse(box((0,0,0),(a,g*2+w,a)),box((L+a,0,0),(b,g*2+w,b)),box((L/2+a/2,g/2+w/4,0),(L+a,w,w)),box((L/2+a/2,-g/2-w/4,0),(L+a,w*q,w*q))),w
FAMS="bar taper step tee ell cross ring plate wideplate ribbed swell wheel crank tray pipe shaft bracket twobars".split()
names=[f"{f}{i}" for f in FAMS for i in range(3)]
_o=np.random.default_rng(2557).permutation(len(names)); CAL=sorted(names[i] for i in _o[:32]); HELD=sorted(names[i] for i in _o[32:])
_p=np.random.default_rng(2557); POSES10=POSES+[tuple(float(x) for x in np.round(Rotation.random(random_state=_p).as_euler("xyz",degrees=True),1)) for _ in range(5)]
def casting(n):
    r=np.random.default_rng([2557,names.index(n)]); s,wall=make(n[:-1],r); vf=mesh_mm(s); h=wall/r.uniform(5,8)
    return vf,round(max(h,(vf[2]*1e3/4e5)**(1/3)),3),wall   # at most 400 000 voxels inside
if __name__=="__main__":
    print("CAL",CAL); print("HELD",HELD); print(POSES10)
    for n in names:
        try: vf,h,w=casting(n); print(n,"cal" if n in CAL else "held","V=%.0f h=%.2f wall/h=%.1f"%(vf[2],h,w/h))
        except Exception as e: print(n,"FAIL",repr(e))
