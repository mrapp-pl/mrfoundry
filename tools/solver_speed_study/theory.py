from cases import *
import itertools
print("one hot cell in a uniform medium, by the update matrix: first factor at which it warms again")
for name,w in (("1 pair (row)",[1.]),("2 pairs",[.5,.5]),("3 pairs (cubic)",[1/3]*3),("dx=dy=2dz",[1/6,1/6,4/6])):
    print("  ",name,"derived 1/(1+sum w_i^2)=",round(1/(1+sum((v/2)**2*2 for v in w)),4))
def hot(ids_shape,f,spacing,latent):
    ids=np.full(ids_shape,t.SAND); c=tuple(n//2 for n in ids_shape); ids[c]=t.METAL
    r=simulate_solidification(t.grid(ids,spacing),t.by_id(t.alloy(freezing=990. if latent<2 else 700.,latent=latent),t.mold(),t.interface(1e9)),initial=t.FILL,settings=RunSettings(end_time_s=2.,safety_factor=f),thermocouples=(Thermocouple("s",tuple((i+.5)*d for i,d in zip(c,spacing))),),outer=OuterConditions({s:Adiabatic() for s in Side}))
    return float(np.max(np.diff(r.thermocouples[0].temperature_k)))
F=np.round(np.arange(.5,1.001,.01),2)
for name,sh,sp in (("row",(41,1,1),(.01,)*3),("sheet",(21,21,1),(.01,)*3),("cubic",(9,9,9),(.01,)*3),("dx=dy=2dz",(9,9,15),(.02,.02,.01))):
    for lat in (1.,5e4,5e5):
        first=[f for f in F if hot(sh,f,sp,lat)>1e-6]; print("  measured",name,"latent",lat,"first factor with a rise:",first[:1])
class Rise:
    name="r"
    def __init__(s,p): s.c=NativeUpdateStep(p); s.q=np.isin(p.material_ids,(1,2)); s.m=0.; s.n=0; Rise.last=s
    def advance(s,o,n,dt):
        r=s.c.advance(o,n,dt); d=(n.temperature_k-o.temperature_k)[s.q].max(); s.m=max(s.m,float(d)); s.n+=d>1e-6; return r
print("whole castings: largest warming of a metal cell in one step, K (number of steps with one)")
for name,ids,ma,ou in cases():
    if name not in("block","freezes at one temperature","alloy conducts 4 times better","thin plate, 2 voxels, thick sand","thin plate, no contact resistance","hot spot beside a small chill","chill at one end"): continue
    out=[]
    for f in (.5,2/3,.75,.8,.9,1.):
        simulate_solidification(t.grid(ids,(3e-3,)*3),ma,initial=FILL,settings=RunSettings(end_time_s=4000.,stop_when_solid=True,safety_factor=f),outer=ou,update_step=Rise); out.append("%.2f: %.2g (%d)"%(f,Rise.last.m,Rise.last.n))
    print("  ",name,"|",", ".join(out),flush=True)
