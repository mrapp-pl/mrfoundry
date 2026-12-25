from shapes import *; from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.inscribed_radius import inscribed_radius
import trimesh
def go(n,m):
    f=distance_field_m(generate_voxel_grid(m,.004)); r=inscribed_radius(f,m); print(n,"r %.5f error %.4f mm cubes %d"%(r.radius_m*1e3,r.max_error_m*1e3,r.program_cubes),flush=True)
for t in (6,12):
    for turn in (0,1):
        m=boxes(((0,0,0),(90,70,t))); m=turned(m,7) if turn else m; g=generate_voxel_grid(m,.004).grid
        print("half diagonal minus half thickness %.4f"%((np.linalg.norm(g.spacing_m)/2*1e3)-t/2),end=" | "); go(f"{t} mm {'turned' if turn else 'axes'}",m)
