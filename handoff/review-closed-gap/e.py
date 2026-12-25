from lib import *
import c,sys
def main():
    def thin(L,T,r,up):
        B=box((-L/2,-L/2,0),(L/2,L/2,T)); f=[cut(B,cyl(r,-.01,T+.02)),cyl(r,0,T+up,3)]
        return comp(*f),(fuse(B,cyl(r,0,T+up)) if up else B)
    for a in ((.4,.02,.06,0.),(.4,.02,.1,.0),(.4,.02,.06,.02)):
        s,e=thin(*a); m=read(s)
        print({k:v for k,v in m.parameters.items()} if a[2]==.06 and a[3]==0 else "")
        run(f"thin {a}",s,e,(None,.0025,.0005) if a[3]==0 else (None,),mesh=m.mesh)
    for r,n in ((.035,16),(.02,16),(.035,24),(.035,8),(.01,8),(.02,8)):
        m=c.join([c.T._plate_with_hole(r,n),c.T._neck(r,n,.5)],True)
        e=c.T._exact_modulus_m(r,n); print("sagitta mm",r*(1-math.cos(math.pi/n))*1e3)
        run(f"STL r{r} n{n}",None,(e,1.),(None,),mesh=m)
if __name__=="__main__": main()
