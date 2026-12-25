from lib import *
def main():
    B=box((-.05,-.05,0),(.05,.05,.05)); write_step(comp(cut(B,cyl(.02,-.01,.07)),cyl(.02,0,.1,7)),Path("neck.step"),"AP214")
    # big plate, small neck, riser of its own body: zone error vs share
    for L in (.3,.5):
        B=box((-L/2,-L/2,0),(L/2,L/2,.03)); r=.02
        base=fuse(cyl(r,0,.05),cyl(.04,.05,.08))
        s=comp(cut(B,cyl(r,-.01,.05)),base); o=fuse(B,base)
        write_step(s,Path(f"big{int(L*1000)}.step"),"AP214"); write_step(o,Path(f"one{int(L*1000)}.step"),"AP214")
if __name__=="__main__": main()
