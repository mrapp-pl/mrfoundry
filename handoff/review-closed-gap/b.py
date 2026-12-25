from lib import *
def main():
    H=(.005,.0025,.00125); B=box((-.05,-.05,0),(.05,.05,.05))
    cube=box((-.05,-.05,-.05),(.05,.05,.05))
    run("ball fills cavity",comp(cut(cube,ball(.03)),ball(.03,turn=7)),cube,H)
    s=comp(cut(cube,ball(.031)),ball(.03,turn=7)); run("ball in cavity, real 1 mm",s,s,H)
    hb=box((-.05,-.05,-.05),(.05,.05,0))
    run("ball in open socket",comp(cut(hb,ball(.03)),ball(.03,turn=7)),fuse(hb,ball(.03)),H)
    s=comp(cut(hb,ball(.0305)),ball(.03,turn=7)); run("ball in socket real 0.5",s,s,H)
    riser=cyl(.03,0,.1); tube=lambda i,o,t=0.:cut(cyl(o,0,.1,t),cyl(i,-.01,.12,t))
    run("sleeve touching riser",comp(riser,tube(.03,.045,7)),cyl(.045,0,.1),H)
    s=comp(riser,tube(.031,.045,7)); run("sleeve 1 mm clear",s,s,H)
    # three bodies
    run("three: plate+neck+sleeve on neck",comp(cut(B,cyl(.02,-.01,.07)),cyl(.02,0,.1,7),cut(cyl(.035,.05,.05,3),cyl(.02,0,.2,3))),fuse(fuse(B,cyl(.02,0,.1)),cyl(.035,.05,.05)),H)
    B2=box((.051,-.05,0),(.1,.05,.05))
    run("three: neck contact + REAL 1 mm slab",comp(cut(B,cyl(.02,-.01,.07)),cyl(.02,0,.1,7),B2),comp(fuse(B,cyl(.02,0,.1)),B2),H,msg=True)
    # body in cavity
    s=comp(cut(cube,box((-.04,-.04,-.04),(.04,.04,.04))),box((-.039,-.039,-.039),(.039,.039,.039))); run("box in cavity real 1 mm all round",s,s,H,msg=True)
    # riser on curved
    cs=hcyl(.05,-.1,.2); rz=cyl(.025,0,.12)
    run("riser cut to curved casting",comp(cs,cut(rz,cs)),fuse(cs,rz),(None,)+H)
    t=gp_Trsf(); t.SetRotation(gp_Ax1(P(0,0,0),gp_Dir(1,0,0)),math.radians(4))
    cs2=BRepBuilderAPI_Transform(cs,t,True).Shape()
    run("riser cut to curved casting, casting turned 4",comp(cs2,cut(rz,cs)),fuse(cs,rz),H)
    # flat riser on ball, wide
    bl=ball(.06); r2=cyl(.045,0,.12); run("wide riser on ball",comp(ball(.06,turn=5),cut(r2,bl)),fuse(bl,r2),H)
    
if __name__=='__main__': main()
