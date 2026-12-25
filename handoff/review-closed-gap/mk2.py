from lib import *
def main():
    t=gp_Trsf(); t.SetRotation(gp_Ax1(P(0,0,0),gp_Dir(0,0,1)),math.radians(7))
    for L,T in ((.3,.03),(.5,.03),(.4,.06)):
        B=box((-L/2,-L/2,0),(L/2,L/2,T)); r=.02 if T<.05 else .025
        # neck r in the hole; riser on it
        base=fuse(cyl(r,0,T+.02),cyl(.05,T+.02,.1)); o=fuse(B,base)
        s=comp(cut(B,cyl(r,-.01,T+.02)),BRepBuilderAPI_Transform(base,t,True).Shape())
        n=int(L*1000); write_step(s,Path(f"big{n}.step"),"AP214"); write_step(o,Path(f"one{n}.step"),"AP214")
if __name__=="__main__": main()
