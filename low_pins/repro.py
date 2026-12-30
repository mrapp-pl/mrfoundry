import sys
from h import *
if sys.argv[1]=='a':   # false doubt: hole + low pin
    from doubt import rep
    B=box((-50,-50,0),(50,50,50)); d=16
    s=cut(B,fuse(cone((25,25,d+3.),5,5,60),cone((25,25,d),.001,5,3.)))
    for h in(.008,): 
        rep(mesh(s),h,'hole'); rep(mesh(fuse(s,box((-30,-30,50),(-25.7,-25.7,52.8)))),h,'hole+pin 4.3x2.8')
else:
    from doubt import rep
    B=box((-50,-50,0),(50,50,25))
    s=cut(B,fuse(cone((25,25,6.5+3.6),6,6,60),cone((25,25,6.5),.001,6,3.6)))
    for bz in ((),(cone((-25,25,25),9.8,9.8,30),)):
        q=fuse(s,*bz) if bz else s
        rep(mesh(q),.005,'hole 6.5 left'+' boss'*len(bz)); rep(mesh(fuse(q,box((-30,-30,25),(-27,-27,27.1)))),.005,'+pin 3x2.1'+' boss'*len(bz))
