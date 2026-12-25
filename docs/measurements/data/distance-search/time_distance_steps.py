"""Time of every step of distance_field_m. usage: dist.py shape cells threads"""

import sys, time, hashlib, numpy as np, trimesh
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.shell_gaps import shells_face_across_gap
from mrfoundry.mesh.surface_distance import surface_distance
from mrfoundry.native import TriangleBvh

shape, cells, th = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])


def sphere(n, r=0.05):
    # latitude/longitude sphere with about n triangles
    k = int(round((n / 4) ** 0.5))
    return trimesh.creation.uv_sphere(r, count=[k, 2 * k])


if shape == "ico5k":
    m = trimesh.creation.icosphere(4, 0.05)
elif shape == "ico82k":
    m = trimesh.creation.icosphere(6, 0.05)
elif shape == "uv100k":
    m = sphere(100_000)
    m.merge_vertices()
elif shape == "torus":
    m = trimesh.creation.torus(0.1, 0.03, major_sections=320, minor_sections=160)
elif shape == "pins":
    base = trimesh.creation.box((0.2, 0.2, 0.02))
    ms = [base]
    for i in range(100):
        c = trimesh.creation.cylinder(0.004, 0.04, sections=64)
        c.apply_translation((-0.09 + 0.02 * (i % 10), -0.09 + 0.02 * (i // 10), 0.025))
        ms.append(c)
    m = trimesh.util.concatenate(ms)
elif shape == "block":  # finely meshed oblique flat faces
    m = trimesh.creation.box((0.1, 0.08, 0.06))
    for _ in range(7):
        m = m.subdivide()
    m.apply_transform(trimesh.transformations.rotation_matrix(0.6, (1, 2, 3)))
s = SurfaceMesh.from_arrays(np.asarray(m.vertices), np.asarray(m.faces), merge_vertices=False)
lo, hi = s.bounds_m
h = (np.prod(hi - lo) / cells) ** (1 / 3)
g = generate_voxel_grid(s, h)
g = g.grid
T = {}


def t(k, f):
    a = time.perf_counter()
    r = f()
    T[k] = time.perf_counter() - a
    return r


st = t("shells", lambda: find_shells(s))
ms_ = t("surface", lambda: material_surface(s, st))
t(
    "gaps",
    lambda: shells_face_across_gap(
        s,
        st,
        ms_,
        width_m=float(np.linalg.norm(g.spacing_m)),
        sample_step_m=min(g.spacing_m),
        threads=th,
    ),
)
t("tree", lambda: TriangleBvh(s.vertices_m, s.faces))
d = t("distance", lambda: surface_distance(g, s, parallel=th, surface=ms_))
print(
    shape,
    len(s.faces),
    "tri",
    "%.3g cells %.3g inside" % (np.prod(g.shape), g.mask.sum()),
    "threads",
    th,
    {k: round(v, 2) for k, v in T.items()},
    "sum %.1f" % (sum(T.values()) - T["tree"]),
    hashlib.sha1(d.distance_m.tobytes() + d.triangle.tobytes()).hexdigest()[:8],
    flush=True,
)
