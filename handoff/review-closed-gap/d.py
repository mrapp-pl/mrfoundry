import c,sys
from lib import *
def main():
    print("STL auto + fine")
    for r,n in ((.02,24),(.035,16),(.035,32),(.01,16)):
        c.go(r,n,n,.5,True,(None,.0005))
    H=(.01,.005,.0025,.00125)
    for r,depth in ((.02,.01),(.035,.01),(.035,.004),(.06,.03),(.005,.05)):
        a=.08; B=box((-a,-a,0),(a,a,.05)); z=.05-depth
        run(f"blind hole r{r*1e3:g} depth {depth*1e3:g}",comp(cut(B,cyl(r,z,.1)),cyl(r,z,depth+.05,7)),fuse(B,cyl(r,z,depth+.05)),H)
    a=.05;B=box((-a,-a,0),(a,a,.05)); one=fuse(B,cyl(.02,0,.1)); hole=cut(B,cyl(.02,-.01,.07))
    for t in (.1,.5,1,3,11): run(f"turn {t}",comp(hole,cyl(.02,0,.1,t)),one,(.005,.0025))
    for d in (.00001,.00005,.0001,.0002): run(f"press fit +{d*1e3} mm",comp(hole,cyl(.02+d,0,.1,7)),one,(.005,.0025))
    for d in (.00001,.00005): run(f"clearance +{d*1e3} mm",comp(hole,cyl(.02-d,0,.1,7)),one,(.005,.0025))
    run("neck auto STEP",comp(hole,cyl(.02,0,.1,7)),one,(None,.008,.012))
    half=lambda s:box((-a,-a,0),(0,a,.05)) if s else box((0,-a,0),(a,a,.05))
    run("split plate",comp(cut(half(1),cyl(.02,-.01,.07)),cut(half(0),cyl(.02,-.01,.07)),cyl(.02,0,.1,7)),one,(.005,.0025))
if __name__=="__main__": main()
