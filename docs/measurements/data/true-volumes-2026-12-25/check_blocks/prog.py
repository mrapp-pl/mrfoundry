from blocks3 import *
from mrfoundry.mesh import DomainBody,MaterialCategory as MC,generate_material_domain
def surf(bs): b=T0.boxes_union_mesh(bs); return SurfaceMesh.from_arrays(b.vertices,b.faces,merge_vertices=False)
def cells(q,u):
    B=[];z=0.
    for k in ("casting","neck","riser"):
        l,w,h=[v*u for v in q[k]]
        if h: B.append(((-l/2,-w/2,z),(l/2,w/2,z+h)))
        z+=h
    g=generate_voxel_grid(surf(B[:1])).grid; r=generate_material_domain([DomainBody("c",MC.CASTING,"fa",surf(B[:1])),DomainBody("r",MC.RISER,"fa",surf(B[1:]))],g,sand_thickness_m=.01,sand_material="fs")
    d=r.domain; met=np.isin(d.material_ids,[b.material_id for b in r.bodies]).any((0,1)); z=np.flatnonzero(met); return [b.cell_count for b in r.bodies],bool((~met[z[0]:z[-1]]).any())
def fixed(q,axes):
    x,y,z=axes[0][:,None,None],axes[1][None,:,None],axes[2][None,None,:]; a=np.full(tuple(len(v) for v in axes),2,np.uint8); e=1e-7; b=0
    for n,m in (("casting",1),("neck",3),("riser",3)):
        l,w,h=q[n]; a[(x>=-l/2-e)&(x<l/2-e)&(y>=-w/2-e)&(y<w/2-e)&(z>=b-e)&(z<b+h-e)]=m; b+=h
    return a
if __name__=="__main__":
    n=D=F=0; gaps=0
    for i in range(130):
        rng=np.random.default_rng([4417,i]); mat=materials(rng); u=lu(rng,5e-4,2.5e-3); q=sizes(rng,i%2==1); sp,off=auto(q,u); ax=grid(q,sp,off,2*max(sp)); a,f=paint(q,ax),fixed(q,ax)
        p,g=cells(q,u); c=[int((a==k).sum()) for k in (1,3)]; cf=[int((f==k).sum()) for k in (1,3)]; D+=c!=p; F+=cf!=p; gaps+=g
        if c!=p and n<6: n+=1; print(i,"program",p,"A4",c,"half-open rule",cf)
    print("differs from the program: A4's rule",D,"half-open rule",F,"of 130; program with sand gap",gaps)
