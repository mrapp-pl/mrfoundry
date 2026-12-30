import sys,time,json,itertools,trimesh,numpy as np
from mrfoundry.geometry import SurfaceMesh,t0
from mrfoundry.mesh import generate_voxel_grid
C=trimesh.creation
def u(*b): return t0.boxes_union_mesh([tuple(tuple(map(float,q)) for q in x) for x in b])
def S(m): return m if isinstance(m,SurfaceMesh) else SurfaceMesh.from_arrays(np.asarray(m.vertices),np.asarray(m.faces))
def rev(prof,n=48): # solid of revolution (r,z) mm
    m=C.revolve(np.array(prof,float)/1e3,sections=n); 
    if m.volume<0: m.invert()
    return m
def rot(M,seed):
    if not seed: return M
    from scipy.spatial.transform import Rotation as R
    return SurfaceMesh.from_arrays(M.vertices_m@R.random(random_state=seed).as_matrix().T,M.faces)
def show(n,M,h=None):
    t=time.perf_counter()
    try: g=generate_voxel_grid(M,h)
    except Exception as e: print(n,'ERR',repr(e)[:200]); return
    w=[(x.quantity.replace('_thickness_m','').replace('narrow_place','NP').replace('hidden_section','HS'),None if x.value is None else round(x.value*1e3,3)) for x in g.warnings]
    pos=[x.message.split(' at (')[1].split(')')[0] if ' at (' in x.message else '' for x in g.warnings if 'narrow' in x.quantity]
    print('%-46s h %.2f wall %s +- %s'%(n,g.grid.max_spacing_m*1e3,g.thinnest_wall_m and round(g.thinnest_wall_m*1e3,2),g.thinnest_wall_uncertainty_m and round(g.thinnest_wall_uncertainty_m*1e3,2)),w,pos,'%.2fs'%(time.perf_counter()-t),flush=True)
B=((0,0,0),(.12,.12,.06))
