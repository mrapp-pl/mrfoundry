import itertools, sys, time, functools, pickle
import numpy as np, trimesh
from scipy.spatial.transform import Rotation
from mrfoundry.geometry import SurfaceMesh
import mrfoundry.mesh.generate as G
from mrfoundry.mesh import generate_voxel_grid
VER='new' if 'finer_grid_opens_gaps' in dir(G) else 'old'
def box(lo,hi): return trimesh.creation.box(bounds=1e-3*np.array([lo,hi],float))
def cyl(r,h,at=(0,0,0),n=24,turn=0):
    c=trimesh.creation.cylinder(radius=r*1e-3,height=h*1e-3,sections=n)
    c.apply_transform(trimesh.transformations.rotation_matrix(np.radians(turn),[0,0,1])); c.apply_translation(1e-3*np.array(at,float)); return c
def ring(ri,ro,h,at=(0,0,0),n=24):
    c=trimesh.creation.annulus(r_min=ri*1e-3,r_max=ro*1e-3,height=h*1e-3,sections=n); c.apply_translation(1e-3*np.array(at,float)); return c
def mesh(parts,rot=None,turned=0,union=None):
    parts=list(parts)
    v=np.vstack([p.vertices for p in parts]); off=itertools.accumulate((len(p.vertices) for p in parts[:-1]),initial=0)
    f=np.vstack([p.faces+o for p,o in zip(parts,off)]).copy(); f[:turned]=f[:turned,::-1]
    if rot is not None: v=v@Rotation.from_euler('xyz',rot,degrees=True).as_matrix().T
    return SurfaceMesh.from_arrays(v,f,merge_vertices=False)
def gen(m,mc): 
    t=time.perf_counter(); g=generate_voxel_grid(m,max_cells=mc); return g,time.perf_counter()-t
def summ(g,t):
    f=g.fill_check
    return dict(h=round(g.grid.max_spacing_m*1e3,3),cells=g.grid.mask.size,wall=None if g.thinnest_wall_m is None else round(g.thinnest_wall_m*1e3,2),
      est=None if g.wall_estimate is None else round(g.wall_estimate.thickness_m*1e3,2),
      surf=round(f.unresolved_surface_fraction,4),surf_ok=f.surface_resolved,gap_ok=f.gaps_resolved,
      gap=round(f.unresolved_gap_fraction,4),thin=f.thin_section_fraction and round(f.thin_section_fraction,4),sec_ok=f.sections_resolved,vol_ok=f.volume_resolved,
      n=len(g.estimate_passes),t=round(t,2),w=sorted({w.quantity for w in g.warnings}))
def analyze(m,mc):
    import mrfoundry.workflow.distance_analysis as D
    from mrfoundry.analysis.hot_spots import find_hot_spots
    D.generate_voxel_grid=functools.partial(generate_voxel_grid,max_cells=mc)
    t=time.perf_counter(); a=D.analyze_casting_model(m); d=time.perf_counter()-t
    return a,d
