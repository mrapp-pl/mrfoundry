"""Follow-up castings, written AFTER the first set, aimed at what broke or could break (no random dimensions)."""
import mine; from mine import *
C.clear(); g=2*3**.5
for k in (6,9,13):   # fin 0.7 of the rib, same casting, finer grids (voxels across the rib)
    add(f"finref_{k}",lambda: fuse(cb((-60-18,0,0),36),cb((60+18,0,0),36),box((0,0,0),(122,16,16)),box((0,0,8+35-1),(116,11.2,72))),16/k,"eq",f"rib 16x16 long 120, fin 11.2 thick 116 long 70 high on it, cubes 36, {k} voxels across the rib")
for k in (4,6,8):    # tray: floor 10, walls 7
    add(f"tray107_{k}",lambda: fuse(box((0,0,0),(160,90,10)),box((0,41.5,30),(160,7,70)),box((0,-41.5,30),(160,7,70)),cb((-50,0,5),30),cb((50,0,5),30)),10/k,"eq",f"floor 160x90x10, two walls 7 thick 65 high along x, cubes 30 at x=+-50, {k} voxels across the floor")
for k in (4,8):
    add(f"wedgeB_{k}",lambda: fuse(box((-70,0,0),(40,40,40)),box((70,0,0),(40,40,40)),box((0,0,-12),(102,14,14)),prism([(-51,-6,-8),(-51,6,-8),(51,3.6,-8),(51,-3.6,-8)],(0,0,100))),14/k,"",f"bar 14 and wall 98 high 12->7.2 from A to B, long 100, cubes 40, {k} voxels")
def steal(second,n=.6,bar=.5):
    p=12.; q=lambda k: 2*(p+k*g)
    parts=[cb((0,0,0),50),cb((90,0,0),50),box((45,0,0),(42,q(0),q(0)))]
    if second: parts+=[cb((-90,0,0),50),box((-45,0,0),(42,q(-.42),q(-.42)))]
    parts+=[box((90,40,0),(q(-n),32,q(-n))),box((90,55+80,0),(q(bar),160,q(bar)))]
    return fuse(*parts)
for s in (0,1): add(f"steal{s}",lambda s=s: steal(s),2.0,"",f"cubes 50, bar 24, {'second bar 21.1 to a third cube, ' if s else ''}neck 19.8 long 30 to a bar 27.5 long 160")
for d in (20,60): add(f"offfin{d}",lambda d=d: fuse(cb((-68,0,0),36),cb((68,0,0),36),box((0,0,0),(102,16,16)),box((-50+d/2+1,0,8+35-1),(d,9,72))),16/7,"",f"rib 16 long 100, fin 9 thick {d} long 70 high starting at cube A, cubes 36")
