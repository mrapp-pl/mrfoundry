"""Study #2480: volume of each body on the automatic grid against the model. Invented castings, whole millimeters."""
import sys,json,math,numpy as np,trimesh
from mrfoundry.geometry import SurfaceMesh,t0
from mrfoundry.mesh import DomainBody,MaterialCategory as C,generate_material_domain,generate_voxel_grid
def surf(m): return SurfaceMesh.from_arrays(m.vertices,m.faces,merge_vertices=False)
def boxes(*b): return surf(t0.boxes_union_mesh([tuple(tuple(v/1000 for v in p) for p in x) for x in b]))
def volume(s): t=np.asarray(s.triangles_m); t=t-t[0,0]; return float(np.einsum('ij,ij->',t[:,0],np.cross(t[:,1],t[:,2]))/6)
assert t0.cube(.02).mesh.triangles_m.shape[1:]==(3,3) and abs(volume(t0.cube(.02).mesh)/8e-6-1)<1e-12
rng=np.random.default_rng(2480); I=lambda a,b:int(rng.integers(a,b+1)); out=open("volumes_2h.jsonl","w")
for n in range(600):
    kind=("block","step","box")[n%3]; L,W=I(60,140),I(50,110)
    if kind=="block": H=I(20,50); cast=[((0,0,0),(L,W,H))]; walls={"height":(2,H,L/4,W/4)}; top=H; seat=(L/2,W/2); room=min(L,W)
    elif kind=="step": a,b=I(10,20),I(24,45); x=I(30,L-25); cast=[((0,0,0),(x,W,a)),((x,0,0),(L,W,b))]; walls={"thin step":(2,a,x/2,W/2),"thick step":(2,b,(x+L)/2,W/2)}; top=b; seat=((x+L)/2,W/2); room=min(L-x,W)
    else: t,b=I(8,15),I(8,18); h=I(35,60); w2=I(18,30); cast=[((0,0,0),(L,W,b)),((0,0,b),(t,W,h)),((L-w2,0,b),(L,W,h))]; walls={"base":(2,b,L/2,W/2),"wall":(0,t,h-3,W/2)}; top=h; seat=(L-w2/2,W/2); room=min(w2,W)
    d=I(max(12,room//2),max(13,room)); hr=I(d,2*d); bodies=[DomainBody("casting",C.CASTING,"fictitious_alloy",boxes(*cast))]; e=1e-3
    bl=boxes(((seat[0]-d/2,seat[1]-d/2,top),(seat[0]+d/2,seat[1]+d/2,top+hr))); cy=trimesh.creation.cylinder(radius=d/2*e,height=hr*e,sections=96); cy.apply_translation((seat[0]*e,seat[1]*e,(top+hr/2)*e))
    A=generate_voxel_grid(bodies[0].surface_mesh).grid; rec=dict(n=n,kind=kind)
    for tag,k in (("h",1),("2h",2)):
        G=A if k==1 else generate_voxel_grid(bodies[0].surface_mesh,spacing_m=[2*x for x in A.spacing_m]).grid; g=generate_material_domain(bodies,G,sand_thickness_m=.02,sand_material="fictitious_sand"); D=g.domain; sp=D.spacing_m; T={}
        for name,(ax,true,*at) in walls.items():
            if ax==2: col=D.material_ids[int((at[0]*e-D.origin_m[0])/sp[0]),int((at[1]*e-D.origin_m[1])/sp[1]),:]
            else: col=D.material_ids[:,int((at[1]*e-D.origin_m[1])/sp[1]),int((at[0]*e-D.origin_m[2])/sp[2])]
            r=np.flatnonzero(col==g.bodies[0].material_id); r=r[:1+int(np.argmax(np.diff(np.append(r,1e9))>1))]; T[name]=100*(len(r)*sp[ax]/(true*e)-1) if len(r) else -100.
        rec[tag]=dict(vol=100*(g.bodies[0].cell_count*math.prod(sp)/volume(bodies[0].surface_mesh)-1),walls=T)
    out.write(json.dumps(rec)+"\n"); out.flush()
