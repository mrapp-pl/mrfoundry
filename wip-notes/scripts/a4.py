# plate between two blocks, with and without a rib along it
from h import *
c=lambda x,y,z,s:((x-s/2,y-s/2,z-s/2),(x+s/2,y+s/2,z+s/2))
base=[c(0,0,0,50),c(180,0,0,54),((0,-40,-7),(180,40,7))]
W={'plate':base,'plate+rib':base+[((0,-5,0),(180,5,24))],'plate+cross rib':base+[((60,-40,0),(70,40,24))]}
P=[(0,0,0),(0,0,1),(0,2,1),(1,2,3),(0,3,0),(7,11,15),(25,-40,33),(0,45,0)]
if __name__=='__main__':
  for k in (sys.argv[1:] or W): report(k,bx(*W[k]),P)
