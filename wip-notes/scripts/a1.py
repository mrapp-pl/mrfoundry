from h import *
c=lambda x,y,z,s:((x-s/2,y-s/2,z-s/2),(x+s/2,y+s/2,z+s/2))
W={
 # beam 20 between unequal cubes with a web 8 thick, 40 high, along it
 'beam+web':[c(0,0,0,50),c(130,0,0,56),((0,-10,-10),(130,10,10)),((0,-4,0),(130,4,50))],
 # web only, two thicknesses side by side
 'thick+thin plate':[c(0,0,0,40),c(120,0,0,44),((0,0,-7),(120,60,7)),((0,-60,-4),(120,1,4))],
 'neck bar neck':[c(0,0,0,40),c(140,0,0,44),((19,-9.5,-9.5),(32,9.5,9.5)),((30,-10,-10),(110,10,10)),((109,-9,-9),(120,9,9))],
}
if __name__=="__main__":
  for k in (sys.argv[1:] or W): report(k,bx(*W[k]))
