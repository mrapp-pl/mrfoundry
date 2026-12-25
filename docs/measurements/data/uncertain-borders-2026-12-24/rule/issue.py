from lib import *
def bb(ctr, *more): return fuse(*[box(c, s) for c, s in ctr], *more)
c40 = (40,)*3
def two(): return bb([((-120,0,0),c40),((120,0,0),c40),((0,0,0),(240,20,20))])
def tee(): return bb([((-120,0,0),c40),((120,0,0),c40),((0,0,0),(240,20,20)),((0,120,0),c40),((0,60,0),(20,120,20))])
def swell(): return bb([((-265,0,0),(160,)*3),((245,0,0),(120,)*3),((0,0,0),(380,60,60)),((0,0,0),(70,)*3)])
def tray(): return bb([((0,0,3),(200,200,6)),((97,0,30),(6,200,60)),((-97,0,30),(6,200,60)),((0,97,30),(200,6,60)),((0,-97,30),(200,6,60))]+[((60*i,60*j,18),(20,20,36)) for i in(1,-1) for j in (1,-1)])
def crank():  # rebuilt: journals r 22, pins r 20, webs 14 thick
    X=(1,0,0); p=[]; x=0
    p.append(cyl((0,0,0),X,22,50)); x=50
    webs=[]
    for k,s in enumerate((1,-1)):
        p.append(box((x+7,s*15,0),(14,80,50))); x+=14
        p.append(cyl((x-1,s*32,0),X,20,34)); x+=32
        p.append(box((x+7,s*15,0),(14,80,50))); x+=14
        L=40 if k==0 else 50
        p.append(cyl((x-1,0,0),X,22,L+1)); x+=L
    return fuse(*p)
def gear():  # rebuilt: rim, web, hub with a shaft end
    Z=(0,0,1)
    rim=cut(cyl((0,0,0),Z,110,40),cyl((0,0,-1),Z,88,42))
    web=cyl((0,0,14),Z,92,12); hub=cyl((0,0,-10),Z,32,60)
    return cut(fuse(rim,web,hub),cyl((0,0,-11),Z,14,62))
ISSUE = {"two":(two,2.5),"tee":(tee,2.5),"swell":(swell,5.0),"tray":(tray,1.212),"crank":(crank,1.51),"gear":(gear,2.238)}
