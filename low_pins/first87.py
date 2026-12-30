# minimal lost doubt search around: thin block + blind hole + low pin + boss
from doubt import *
for bw in (9.5,9.8,10.5):
  for d in (5.8,6.5,7.5):
    B=box((-50,-50,0),(50,50,25)); s=cut(B,fuse(cone((28,28,d+3),5,5,60),cone((28,28,d),.001,5,3.))); s=fuse(s,cone((-28,28,25),bw,bw,30))
    for n,q in (('no pin',s),('+pin 3x2.1',fuse(s,box((-29.5,-29.5,25),(-26.5,-26.5,27.1))))): 
        r=hot_spot_convergence(mesh(q),.005); print('wt17' if NEW else 'wt15',bw,d,n,r.is_confirmed,[(w.quantity[:18],round(w.value*1000,2)) for w in r.doubtful_warnings])
