import numpy as np,trimesh,time
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
for g,L,t,T,fl in((.3,80,10,30,[13]),(.2,60,8,30,[13]),(.05,60,5,30,[0,13])):
    b=trimesh.util.concatenate([trimesh.creation.box(bounds=x) for x in([[0,0,0],[L,L,t]],[[0,0,t+g],[L,L,t+g+T]])])
    f=np.array(b.faces); f[fl]=f[fl][:,::-1]; q=time.time()
    r=generate_voxel_grid(SurfaceMesh.from_arrays(np.asarray(b.vertices)*1e-3,f),refine_to_cells=1_000_000)
    print(g,t,r.thinnest_wall_m,r.thinnest_wall_uncertainty_m,r.grid.cell_count,[w.quantity for w in r.warnings],round(time.time()-q))
