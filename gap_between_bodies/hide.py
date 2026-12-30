"""Thin body joined to a thick one across a closed gap: is the thin wall still told?"""
import sys,time,dataclasses,numpy as np,trimesh
import mrfoundry.mesh.generate as G
from mrfoundry.geometry.surface_mesh import SurfaceMesh
CAP=float(sys.argv[1]); of=G._FillSource.check
def check(self,filled,thin,*a,**k):
    r=of(self,filled,thin,*a,**k); g=filled.grid
    if CAP<0 or r.gaps_resolved or len(self.structure.shells)<2 or np.prod(g.shape)<CAP or not g.mask.any(): return r
    b=G.separate_bodies(self.surface_mesh,self.structure)
    return dataclasses.replace(r,unresolved_gap_fraction=G.closed_gap_share_within_bodies(self.surface_mesh,g,b,self.on_boundary))
G._FillSource.check=check
def box(lo,hi): return trimesh.creation.box(bounds=[lo,hi])
def mesh(*s):
    b=trimesh.util.concatenate(list(s)); return SurfaceMesh.from_arrays(np.asarray(b.vertices)*1e-3,b.faces,merge_vertices=False)
C={
 'plate5_under_block':(5,[box([0,0,0],[120,120,5]),box([0,0,5.2],[120,120,65.2])]),
 'plate5_wider':(5,[box([0,0,0],[160,160,5]),box([20,20,5.2],[140,140,65.2])]),
 'two_plates10':(10,[box([0,0,0],[200,150,10]),box([0,0,10.2],[200,150,20.2])]),
 'pad8_in_recess':(8,[box([0,0,0],[150,150,50]),box([40,40,50.2],[110,110,58.2])]),
 'pad12_small':(12,[box([0,0,0],[150,150,50]),box([55,55,50.2],[95,95,62.2])]),
}
for n,(t,s) in C.items():
    t0=time.time(); g=G.generate_voxel_grid(mesh(*s),refine_to_cells=1_000_000,parallel=1)
    w=g.thinnest_wall_m; u=g.thinnest_wall_uncertainty_m
    print(n,'true',t,'wall',w and round(w*1e3,2),'+-',u and round(u*1e3,2),'h',round(g.grid.max_spacing_m*1e3,3),'M',round(g.grid.mask.size/1e6,1),'s',round(time.time()-t0,1),flush=True)
    for x in g.warnings: print('   ',x.quantity,'|',x.message[:170])
