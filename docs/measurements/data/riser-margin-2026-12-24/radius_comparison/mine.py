import json,time; from shapes import *
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.inscribed_radius import inscribed_radius
out={}
for n,(m,h,x) in shapes().items():
    g=generate_voxel_grid(m,h); f=distance_field_m(g); t=time.time(); r=inscribed_radius(f,m); print(n,{k:getattr(r,k) for k in r.__dataclass_fields__ if k!="warnings"},r.max_error_m,"field",f.max_m,"exact mm",x,round(time.time()-t,2),flush=True)
    out[n]=dict(low=r.radius_m,err=r.max_error_m,center=[float(c) for c in r.center_m],field=float(f.max_m))
json.dump(out,open("mine.json","w"))
