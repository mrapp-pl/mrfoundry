from issue import *
def crankp(rj,rp,tw,ww,hw,Lp,Lj,e):
    X=(1,0,0); p=[cyl((0,0,0),X,rj,Lj)]; x=Lj
    for k,s in enumerate((1,-1)):
        p.append(box((x+tw/2,s*e/2,0),(tw,hw,ww))); x+=tw
        p.append(cyl((x-1,s*e,0),X,rp,Lp+2)); x+=Lp
        p.append(box((x+tw/2,s*e/2,0),(tw,hw,ww))); x+=tw
        p.append(cyl((x-1,0,0),X,rj,Lj+1)); x+=Lj
    return fuse(*p)
if __name__=="__main__":
  for par in [(25,22,18,60,110,40,50,40),(25,25,18,60,110,40,50,40),(28,24,20,56,100,40,50,36),(25,25,25,60,110,40,50,40),(25,22,22,70,100,36,40,35),(22,20,18,50,90,36,40,32)]:
    vf=mesh_mm(crankp(*par)); print(par,"V=%.1f"%vf[2],flush=True)
    for i,p in enumerate(POSES):
        fl,R=field_of(vf,p,1.9); a,k=analyze(fl); r=record(a,R)
        print("  ",i,"  ".join("(%.0f %.0f) r%.1f V%.0f%s"%(z["core"][0],z["core"][1],z["r"],z["V"],"[%d]"%(100*z["warn"]) if z["warn"] else "") for z in sorted(r,key=lambda z:z["core"])),flush=True)
