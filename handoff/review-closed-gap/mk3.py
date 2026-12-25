from lib import *
def main():
    B=box((-.05,-.05,0),(.05,.05,.05)); W=box((.05,-.05,.02),(.10,.05,.03)); L=.75
    big=box((.10,-L/2,0),(.10+L,L/2,.05)); all_=fuse(fuse(B,W),big); r=.035
    write_step(comp(cut(all_,cyl(r,-.01,.07)),cyl(r,0,.1,7)),Path("lobe.step"),"AP214")
    write_step(fuse(all_,cyl(r,0,.1)),Path("lobe1.step"),"AP214")
if __name__=="__main__": main()
