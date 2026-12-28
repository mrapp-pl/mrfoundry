import sys

sys.argv = ["x", "9"]
D = sys.path[0] + "/"
exec(open(D + "exp.py").read().split("for k,(n,m,w)")[0])
exec(open(D + "corner.py").read().split("for n,(v,f) in X.items()")[0].split("exec(src)")[1])
LOG = []
CON = [None]


class H:  # record contacts source of the running search
    pass


orig = G._FillSource.estimate


def est(self, grid, parallel):
    CON[0] = self.contacts
    return orig(self, grid, parallel)


G._FillSource.estimate = est


def Bs(grid, **k):
    first = []
    ie = k.get("is_edge")
    if ie:

        def rec(ix):
            r = ie(ix)
            if not r and not first:
                first.append(ix)
            return r

        k["is_edge"] = rec
    e = real(grid, **k)
    if e is None or e.hidden_max_distance_m is None:
        return e
    if (
        e.hidden_thickness_m / e.spacing_m >= 4 * (1 - 1e-6)
        and e.hidden_thickness_m < e.thickness_m
    ):
        c = np.asarray(grid.origin_m) + (np.asarray(first[0]) + 0.5) * np.asarray(grid.spacing_m)
        LOG.append(
            (CON[0].growth_rate(c, e.spacing_m), e.hidden_thickness_m * 1e3, e.spacing_m * 1e3)
        )
        return dataclasses.replace(
            e,
            max_distance_m=e.hidden_max_distance_m,
            thickness_m=e.hidden_thickness_m,
            hidden_max_distance_m=None,
            hidden_thickness_m=None,
        )
    return e


G.estimate_thinnest_wall = Bs
print(
    "REAL WALLS: shape | sections counted | growth min median max | of which off by more than 2 voxels"
)
for n, m, w in meshes():
    LOG.clear()
    rng = np.random.default_rng(21)
    R0 = [np.eye(3)] + [Rotation.random(random_state=100 + i).as_matrix() for i in range(5)]
    for R in R0:
        mr = sm(m.vertices_m @ R.T, m.faces)
        for i in range(2):
            G.generate_voxel_grid(relist(mr, rng), max_cells=1_500_000)
    if LOG:
        s = np.array([l[0] for l in LOG])
        bad = [
            (round(l[0], 3), round(l[1], 1), round(l[2], 2))
            for l in LOG
            if w is None or abs(l[1] - w) > 2 * l[2]
        ]
        print(
            f"{n} | {len(s)} | {s.min():.3f} {np.median(s):.3f} {s.max():.3f} | {bad[:6]}",
            flush=True,
        )
print("CORNERS")
for n, (v, f) in X.items():
    LOG.clear()
    for s in range(60):
        G.generate_voxel_grid(
            sm(v @ Rotation.random(random_state=s).as_matrix().T, f), max_cells=400_000
        )
    s = np.array([l[0] for l in LOG])
    print(
        f"{n} | {len(s)} | ",
        (f"{s.min():.3f} {np.median(s):.3f} {s.max():.3f}" if len(s) else ""),
        [(round(a, 3), round(b, 1), round(c, 2)) for a, b, c in LOG[:8]],
        flush=True,
    )
