from lib import *
def main():
    B=box((-.05,-.05,0),(.05,.05,.05)); H=(.005,.0025,.00125)
    r=.02
    one=fuse(B,cyl(r,0,.1))
    def neck(r1,r2,t=7.): return comp(cut(B,cyl(r1,-.01,.07)),cyl(r2,0,.1,t))
    run("neck in hole",neck(r,r),one,H,msg=True)
    for g in (.0003,.001,.002):
        s=neck(r+g,r); run(f"REAL ring gap {g*1e3} mm",s,s,H)
    for g in (.0003,.001,.002,.0024,.003,.0049):
        s=comp(box((0,0,0),(.05,.05,.05)),box((.05+g,0,0),(.1+g,.05,.05)),box((.13,0,0),(.1713,.05,.05)))
        run(f"REAL slab gap {g*1e3}",s,s,(.005,.0025))
    # large plates stacked with real gap
    s=comp(box((0,0,0),(.2,.2,.02)),box((0,0,.021),(.2,.2,.041))); run("two plates 20 mm, real 1 mm gap",s,s,H,msg=True)
    s=comp(*[box((0,0,k*.011),(.2,.2,k*.011+.01)) for k in range(6)]); run("stack of 6 plates 10 mm real 1 mm",s,s,H)
    # partly closed: wedge gap
    t=gp_Trsf(); t.SetRotation(gp_Ax1(P(0,0,.0202),gp_Dir(0,1,0)),math.radians(-3))
    s=comp(box((0,0,0),(.1,.1,.02)),BRepBuilderAPI_Transform(box((0,0,.0202),(.1,.1,.0402)),t,True).Shape()); run("wedge gap 0.2..5 mm real",s,s,H)
    # overlap with notch
    s=comp(ball(.03),ball(.03,x=.05,turn=20)); run("two balls overlapping (notch)",s,fuse(ball(.03),ball(.03,x=.05)),H)
    s=comp(ball(.03),ball(.03,x=.0595,turn=20)); run("two balls barely overlapping",s,fuse(ball(.03),ball(.03,x=.0595)),H)
    s=comp(ball(.03),ball(.03,x=.061,turn=20)); run("two balls, 1 mm gap",s,s,H)
    s=comp(box((-.1,-.1,-.02),(.1,.1,0)),hcyl(.05,-.1,.2,z=.0501)); run("cylinder over plate, 0.1 mm gap",s,s,H)
    s=comp(box((-.1,-.1,-.02),(.1,.1,0)),hcyl(.05,-.1,.2,z=.0499)); run("cylinder lies on plate overlap .1 mm",s,fuse(box((-.1,-.1,-.02),(.1,.1,0)),hcyl(.05,-.1,.2,z=.0499)),H)
    
if __name__=='__main__': main()
