from h import *
from mrfoundry.mesh import generate_voxel_grid
B=box((-50,-50,0),(50,50,50))
def plus(w,h,L=40): return mesh(fuse(B,box((-L/2,-w/2,50),(L/2,w/2,50+h)),box((-w/2,-L/2,50),(w/2,L/2,50+h))))
def rib(w,h,L=40): return mesh(fuse(B,box((-L/2,-w/2,50),(L/2,w/2,50+h))))
def letterE(w,h): return mesh(fuse(B,box((-10,-15,50),(-10+w,15,50+h)),*[box((-10,y-w/2,50),(10,y+w/2,50+h)) for y in (-15+w/2,0,15-w/2)]))
for n,m in (('plus10x7',plus(10,7)),('plus10x6',plus(10,6)),('rib10x7',rib(10,7)),('rib10x6',rib(10,6)),('E 1.5x1',letterE(1.5,1)),('E1.5x.9',letterE(1.5,.9)),('E 3x2',letterE(3,2)),('E 3x2.2',letterE(3,2.2)),('plus3x2.2',plus(3,2.2)),('rib3x2.2',rib(3,2.2)),):
  for sp in (None,.004,.008,.012,.015,.02):
    g=generate_voxel_grid(m,**({} if sp is None else {'spacing_m':sp}))
    w=[(x.quantity,x.value,x.message[:75]) for x in g.warnings if 'narrow' in x.quantity]
    print(n,sp,'dx',round(g.grid.max_spacing_m*1000,2),'est',g.thinnest_wall_m and round(g.thinnest_wall_m*1000,1),w)
