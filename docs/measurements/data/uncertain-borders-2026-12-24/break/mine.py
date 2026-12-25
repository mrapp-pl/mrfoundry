"""My castings. seed 20261225 (SEED.txt). name -> (shape, h_mm, kind) kind: 'eq' all zones must be equal; 'pair' equal within listed; '' none"""
import numpy as np
from lib import box,cyl,cone,fuse,cut,mesh_mm,POSES
from scipy.spatial.transform import Rotation
R0=np.random.default_rng(20261225)
RP=[tuple(float(x) for x in np.round(Rotation.random(random_state=R0).as_euler("xyz",degrees=True),1)) for _ in range(3)]
P8=[*POSES,*RP]
def u(a,b): return float(np.round(R0.uniform(a,b),1))
def prism(poly,vec):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon,BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt,gp_Vec
    p=BRepBuilderAPI_MakePolygon()
    for q in poly: p.Add(gp_Pnt(*map(float,q)))
    p.Close(); return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(p.Wire()).Face(),gp_Vec(*map(float,vec))).Shape()
cb=lambda c,a: box(c,(a,a,a)); X,Y,Z=(1,0,0),(0,1,0),(0,0,1); tan=lambda d: np.tan(np.radians(d))
C={}
def add(n,f,h,kind="",dims=""): C[n]=(f,h,kind,dims)
# 1 wall between two equal blocks, thinner upward (total taper angle)
for d in (1,2.5,5):
    t=u(10,12);H=u(60,75);L=u(80,110);a=u(28,32); t1=max(t-H*tan(d),4.5)
    add(f"tapH{d}",lambda t=t,t1=t1,H=H,L=L,a=a: fuse(prism([(-L/2-1,-t/2,0),(-L/2-1,t/2,0),(-L/2-1,t1/2,H),(-L/2-1,-t1/2,H)],(L+2,0,0)),box((-L/2-a/2,0,H/2),(a,a,H)),box((L/2+a/2,0,H/2),(a,a,H))),t/5.5,"eq",f"wall {t}->{t1:.1f} high {H} long {L} blocks {a}")
# 2 wall thicker along the way from A to B
for d in (1,2.5,5):
    t=u(7,8);H=u(40,60);L=u(80,100);t1=t+L*tan(d);a=t1+u(9,12)
    add(f"tapL{d}",lambda t=t,t1=t1,H=H,L=L,a=a: fuse(prism([(-L/2,-t/2,0),(-L/2,t/2,0),(L/2,t1/2,0),(L/2,-t1/2,0)],(0,0,H)),box((-L/2-a/2+1,0,H/2),(a,a,H)),box((L/2+a/2-1,0,H/2),(a,a,H))),t/5,"",f"wall {t}->{t1:.1f} high {H} long {L} blocks {a:.1f}")
# 3 thin plate, 3 4 5 voxels, equal bosses on a symmetric pattern
for k,n in ((3,4),(4,2),(5,4)):
    t=u(6,8);A=u(130,170);b=u(3,3.6)*t
    add(f"thin{k}",lambda t=t,A=A,b=b,n=n: fuse(box((0,0,0),(A,A if n==4 else A/2,t)),*[cyl((x*A/4,y*A/4,-b/2),Z,b/2,b) for x,y in ([(1,1),(1,-1),(-1,1),(-1,-1)] if n==4 else [(1,0),(-1,0)])]),t/k,"eq",f"plate {A} t {t} bosses d {b:.1f} n {n}")
# 4 thick blocks, shallow neck: neck radius = block radius - q diagonals
for q in (1.2,1.6):
    a=u(38,44);h=2.0;g=h*3**.5;w=a-2*q*g;L=u(10,60)
    add(f"shallow{q}",lambda a=a,w=w,L=L: fuse(cb((-L/2-a/2,0,0),a),cb((L/2+a/2,0,0),a),box((0,0,0),(L+2,w,w))),h,"eq",f"blocks {a} neck {w:.1f} long {L}")
# 5 rings
r=u(50,60);t=u(8,10);H=u(30,45)
add("ring3",lambda r=r,t=t,H=H: fuse(cut(cyl((0,0,0),Z,r+t/2,H),cyl((0,0,-1),Z,r-t/2,H+2)),*[cyl((r*np.cos(k),r*np.sin(k),0),Z,1.5*t,H) for k in np.arange(3)*2*np.pi/3]),t/5.2,"eq",f"tube wall {t} r {r} high {H} 3 bosses r {1.5*t:.1f}")
r=u(50,60);t=u(8,10);H=u(30,45)
add("ring2x",lambda r=r,t=t,H=H: fuse(cut(cyl((0,0,0),Z,r+t/2,H),cyl((0,0,-1),Z,r-t/2,H+2)),cyl((r,0,0),Z,1.4*t,H),cyl((-r,0,0),Z,2.4*t,H)),t/5.2,"",f"tube wall {t} r {r} high {H} bosses r {1.4*t:.1f} {2.4*t:.1f}")
# 6/8 very different radii
t=u(7,9);A=u(130,150)
add("bigsmall",lambda t=t,A=A: fuse(box((0,0,0),(A,A*.6,t)),cb((-A/4,0,0),6*t),cb((A/3,0,0),2.4*t)),t/5,"",f"plate {A}x{A*.6:.0f} t {t} cubes {6*t:.1f} {2.4*t:.1f}")
t=u(9,11);L=u(50,70)
add("tiny",lambda t=t,L=L: fuse(cb((0,0,0),70),box((35+L/2,0,0),(L+2,t,t)),cb((35+L+t,0,0),2*t)),t/5,"",f"cube 70 bar {t} long {L} cube {2*t:.1f}")
# 7 several bodies
t=u(8,9)
def bodies(t=t):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    one=lambda y: fuse(box((0,y,0),(120,50,t)),cb((-40,y,0),3*t),cb((40,y,0),3*t))
    return BRepAlgoAPI_Fuse(one(0),one(70)).Shape()
add("bodies2",bodies,t/5,"eq",f"two plates 120x50x{t}, 20 apart, two cubes {3*t:.1f} each")
# 9 bare grid of a thin plate: see BARE
C["bare"]=C["thin5"]
# 10 thin fin on a rib between two equal blocks
for i,f in enumerate((.35,.55,.7)):
    w=u(14,18);L=u(100,130);H=u(50,70);a=2.2*w;t=f*w
    add(f"fin{int(100*f)}",lambda w=w,L=L,H=H,a=a,t=t: fuse(cb((-L/2-a/2,0,0),a),cb((L/2+a/2,0,0),a),box((0,0,0),(L+2,w,w)),box((0,0,w/2+H/2-1),(L*.96,t,H+2))),min(t/4.2,w/6),"eq",f"rib {w}x{w} long {L} fin {t:.1f} high {H} blocks {a:.1f}")
# 11 star of blocks, bars thinner by just over 0.4 diagonals of radius each: chained steps
h=2.0;g=h*3**.5;w0=u(24,26);L=u(60,80)
add("chain",lambda w0=w0,L=L,g=g: fuse(*[cb((i*(L+38),0,0),38) for i in range(5)],*[box(((i+.5)*(L+38),0,0),(L+2,w0-2*.42*g*i,w0-2*.42*g*i)) for i in range(4)]),h,"",f"5 cubes 38 in a row, bars {w0} minus {2*.42*g:.2f} each, long {L}")
add("chainrib",lambda w0=w0,L=L,g=g: fuse(cb((-L-19,0,0),38),cb((L+19,0,0),38),box((0,0,0),(2*L+2,w0,w0)),box((0,60,0),(2*(w0/2+1.7*g),70,w0-2*.55*g)),cb((0,115,0),w0+4*g)),h,"",f"T: bar {w0}, third arm lower pass by 0.55 g, block {w0+4*g:.1f}")
# 13 spacings of one tray-like casting (two equal blocks, floor and wall)
t=u(8,9);A=u(110,130)
for k in (4,5.7,8):
    add(f"angle_{k}",lambda t=t,A=A: fuse(box((0,0,0),(A,60,t)),box((0,30-t/2,35-t/2),(A,t,70)),box((-A*.3,-5,0),(26,26,26)),box((A*.3,-5,0),(26,26,26))),t/k,"eq",f"floor and wall {t}, {A} long, wall 70 high, cubes 26, {k} voxels")
# 14 wedge between equal things with a bar bypass: wall on A side, thinning toward B
t=u(12,13);L=u(80,90);
for k in (5,10):
    add(f"wedge_{k}",lambda t=t,L=L: fuse(box((-L/2-20,0,0),(41,41,41)),box((L/2+20,0,0),(41,41,41)),box((0,0,-14),(L+2,t,t)),prism([(-L/2-1,-t/2,-10),(-L/2-1,t/2,-10),(L/2+1,t*.35,-10),(L/2+1,-t*.35,-10)],(0,0,70))),t/k,"",f"bar {t} and wall 70 high {t}->{t*.7:.1f}, long {L}, cubes 41, {k} voxels")
# 15 U wall
t=u(8,9)
add("uwall",lambda t=t: fuse(box((0,0,0),(100,t,50)),box((-50,40,0),(t,80,50)),box((50,40,0),(t,80,50)),box((-50,80,0),(28,28,50)),box((50,80,0),(28,28,50))),t/5.3,"eq",f"U of walls {t} high 50, 100x80, blocks 28")
# 16 four equal columns on a thin-walled box corner frame: crossing walls
t=u(8,9)
add("crossw",lambda t=t: fuse(box((0,0,0),(130,t,50)),box((0,0,0),(t,130,50)),*[box((65*c,65*s,0),(26,26,50)) for c,s in ((1,0),(-1,0),(0,1),(0,-1))]),t/5.3,"eq",f"cross of walls {t} high 50, 130 long, 4 blocks 26")
# 17 thin fins off two equal bosses' plate, ribs at 90 deg, edge pad
t=u(10,12)
add("platefin",lambda t=t: fuse(box((0,0,0),(130,50,t)),cb((-45,0,0),3*t),cb((45,0,0),3*t),box((0,0,30),(56,.5*t,62))),t/7,"eq",f"plate 130x50x{t}, cubes {3*t:.1f}, fin {.5*t:.1f} thick 56 long 61 high in the middle")
if __name__=="__main__":
    print("poses",P8)
    for n,(f,h,k,d) in C.items(): vf=mesh_mm(f()); print(n,"h=%.3f V=%.1f cm3 vox=%.0fk"%(h,vf[2],vf[2]/h**3),k,d,flush=True)
