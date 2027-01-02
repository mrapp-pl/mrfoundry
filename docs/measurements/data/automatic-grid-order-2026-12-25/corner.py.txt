import sys

sys.argv = ["x", "9"]
src = open(sys.path[0] + "/exp.py").read().split("for k,(n,m,w)")[0]
exec(src)
from scipy.spatial.transform import Rotation


def hull(p):
    h = trimesh.convex.convex_hull(np.array(p, float) * 1e-3)
    return np.asarray(h.vertices), np.asarray(h.faces)


W = lambda a, skew: hull(
    [
        (0, 0, 0),
        (50, 0, 0),
        (50, 0, 50 * tan(radians(a))),
        (0, 50, 0),
        (50, 50 + skew, 0),
        (50, 50 + skew, 50 * tan(radians(a))),
    ]
)
L = 52.5
X = {
    "right corner tetrahedron 50": hull([(0, 0, 0), (50, 0, 0), (0, 50, 0), (0, 0, 50)]),
    "regular tetrahedron": hull([(0, 0, 0), (50, 50, 0), (50, 0, 50), (0, 50, 50)]),
    "wedge 45, oblique end": W(45, 25),
    "wedge 60, oblique end": W(60, 25),
    "pyramid 60 x 60 x 50": hull([(0, 0, 0), (60, 0, 0), (60, 60, 0), (0, 60, 0), (30, 30, 50)]),
    "hexagonal bar 40": hull(
        [
            (20 * np.cos(k * np.pi / 3), 20 * np.sin(k * np.pi / 3), z)
            for k in range(6)
            for z in (0, 100)
        ]
    ),
    "box 100x60x40": hull([(x, y, z) for x in (0, 100) for y in (0, 60) for z in (0, 40)]),
}
for n, (v, f) in X.items():
    for name, fn in (("main", real), ("B   ", B)):
        G.estimate_thinnest_wall = fn
        out = []
        for s in range(24):
            R = Rotation.random(random_state=s).as_matrix()
            g = G.generate_voxel_grid(sm(v @ R.T, f), max_cells=1_000_000)
            out.append(
                (round(g.thinnest_wall_m * 1e3, 1), int(np.prod(g.grid.shape)), len(g.warnings))
            )
        w = sorted(o[0] for o in out)
        print(
            f"{n} | {name} | at limit {sum(o[1] > 8e5 for o in out)}/24 | wall min {w[0]} median {w[12]} max {w[-1]} | without warning {sum(o[2] == 0 for o in out)}, smallest wall without warning {min([o[0] for o in out if o[2] == 0], default=None)} | median cells {sorted(o[1] for o in out)[12]}",
            flush=True,
        )
