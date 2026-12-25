from fresh import *
import fresh
from mrfoundry.geometry.t0 import boxes_union_mesh
# K1: square journals 26, webs 40 x 18 x 80, pins 26 at z offsets, end blocks
bx=[];x=0
def add(L,sy,sz,z=0):
    global x; bx.append(c(x+L/2,0,z,L,sy,sz)); x+=L
add(36,58,58); 
for z in(34,-34,-34,34):
    add(40,26,26); add(18,44,100,z*.5); add(36,26,26,z); add(18,44,100,z*.5)
add(40,26,26); add(36,52,52)
N.clear(); N['K1']=(*box(bx),None,None)
P=70; blk={(0,0):50,(2,0):46,(1,1):54,(0,2):46,(2,2):50,(2,1):44}
N['K2']=(*box([c(i*P,j*P,0,s,s,s) for (i,j),s in blk.items()]+[c(P,j*P,0,2*P+20,20,20) for j in range(3)]+[c(i*P,P,0,20,2*P+20,20) for i in range(3)]),None,None)
