import sys,time,resource,numpy as np,trimesh
from scipy.spatial.transform import Rotation as R
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate as G, generate_voxel_grid
B=lambda a,b: trimesh.creation.box(bounds=(a,b))
def cyl(r,z0,z1,x=0,y=0,n=96):
    c=trimesh.creation.cylinder(radius=r,height=z1-z0,sections=n); c.apply_translation((x,y,(z0+z1)/2)); return c
def ann(ri,ro,z0,z1,n=96):
    c=trimesh.creation.annulus(r_min=ri,r_max=ro,height=z1-z0,sections=n); c.apply_translation((0,0,(z0+z1)/2)); return c
def sm(*ms,rot=None):
    m=trimesh.util.concatenate(list(ms)); v=np.asarray(m.vertices)
    if rot: v=R.from_euler('xyz',rot,degrees=True).apply(v)
    return SurfaceMesh.from_arrays(v*1e-3,m.faces)
def run(name,mesh,msg=False,**k):
    t=time.time()
    try: g=generate_voxel_grid(mesh,**k)
    except Exception as e: print(name,'EXC',type(e).__name__,str(e)[:200],flush=True); return
    w=g.thinnest_wall_m; u=g.thinnest_wall_uncertainty_m
    print(f"{name}: wall={None if w is None else round(w*1e3,2)} u={None if u is None else round(u*1e3,2)} h={g.grid.max_spacing_m*1e3:.3f} cells={g.grid.cell_count/1e6:.2f}M stable={g.estimate_stable} passes={len(g.estimate_passes)} gapfrac={g.fill_check.unresolved_gap_fraction:.3f} t={time.time()-t:.0f}s maxrss={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1e6:.1f}G",flush=True)
    for x in g.warnings: print("    ",x.quantity,':',x.message if msg else x.message[:170],flush=True)
    return g
