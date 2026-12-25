import numpy as np, trimesh
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.analysis.modulus import casting_modulus

for s in (
    (0, 0, 0),
    (0.038, 0.019, 0.013),
    (0.075, 0.038, 0.025),
    (0.15, 0.075, 0.05),
    (0.3, 0.15, 0.1),
    (3, 1.5, 1),
):
    a = trimesh.creation.box((0.06, 0.05, 0.03))
    b = a.copy()
    b.apply_translation(np.array(s) * 1e-6)
    m = SurfaceMesh.from_arrays(
        np.r_[a.vertices, b.vertices], np.r_[a.faces, b.faces + 8], merge_vertices=False
    )
    r = casting_modulus(generate_voxel_grid(m, 0.0025).grid, m)
    print(s, round(r.cooling_area_m2 * 1e4, 3), round(r.modulus_m * 1e3, 3))
