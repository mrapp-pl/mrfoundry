from h import *
from mrfoundry.mesh.surface_distance import CellDistance, surface_distance
for w in (0.5,1.0,1.2,2.0,3.0,4.0):
  for x0 in (0,):
    s=bx(((0,0,0),(16,16,10)),((7,0,9),(7+w,16,24)))
    m=SurfaceMesh.from_arrays(np.asarray(s.vertices),np.asarray(s.faces),merge_vertices=False)
    g=generate_voxel_grid(m,.002).grid; sp=np.asarray(g.spacing_m); c=np.asarray(g.origin_m)+(np.argwhere(g.mask)+.5)*sp
    d=surface_distance(g,m).distance_m[g.mask].astype(float); cd=CellDistance(m,g.spacing_m)
    k=(c[:,2]>.013)&(c[:,2]<.022)&(c[:,1]>.003)&(c[:,1]<.013)
    print(f'wall {w} mm (true radius {w/2}): centers x',np.unique(np.round(c[k,0]*1e3,3)),'center distances mm',np.unique(np.round(d[k]*1e3,6)),'search mm',np.unique(np.round(cd.search_m(c[k],d[k])*1e3,3)),'is_above(1.02*radius)',cd.is_above(c[k],d[k],w/2e3*1.02).mean())
