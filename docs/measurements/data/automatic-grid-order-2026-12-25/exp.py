import sys, time, json, dataclasses, collections

part = int(sys.argv[1])
LIM = 5_000_000
from shapes import *
import mrfoundry.mesh.generate as G
from mrfoundry.mesh import Alignment
from mrfoundry.mesh.alignment import ReferencePlane
from mrfoundry.analysis.modulus import casting_modulus

real = G.estimate_thinnest_wall


def B(grid, **k):
    e = real(grid, **k)
    if e is None or e.hidden_max_distance_m is None:
        return e
    if (
        e.hidden_thickness_m / e.spacing_m >= 4 * (1 - 1e-6)
        and e.hidden_thickness_m < e.thickness_m
    ):
        return dataclasses.replace(
            e,
            max_distance_m=e.hidden_max_distance_m,
            thickness_m=e.hidden_thickness_m,
            hidden_max_distance_m=None,
            hidden_thickness_m=None,
        )
    return e


def info(g, t):
    return dict(
        wall=round(g.thinnest_wall_m * 1e3, 2) if g.thinnest_wall_m else None,
        unc=g.thinnest_wall_uncertainty_m and round(g.thinnest_wall_uncertainty_m * 1e3, 2),
        h=round(g.grid.max_spacing_m * 1e3, 3),
        cells=int(np.prod(g.grid.shape)),
        warn=sorted({w.quantity for w in g.warnings}),
        t=round(t, 2),
    )


for k, (n, m, w) in enumerate(meshes()):
    if k % 2 != part:
        continue
    row = dict(name=n, expected=w)
    for v, f in (("main", real), ("B", B)):
        G.estimate_thinnest_wall = f
        rng = np.random.default_rng(11)
        orders = []
        shifts = []
        for i in range(20):
            mm_ = m if i == 0 else relist(m, rng)
            t = time.time()
            g = G.generate_voxel_grid(mm_, max_cells=LIM)
            t = time.time() - t
            orders.append(info(g, t))
            if i == 0:
                r = casting_modulus(g.grid, mm_)
                row[v + "_modulus_mm"] = round(getattr(r, "modulus_m", None) * 1e3, 4)
        lo = m.vertices_m.min(0)
        for i in range(8):
            q = lo + rng.random(3) * 0.01
            al = Alignment.reference_planes(
                *(ReferencePlane("p" + x, x, float(c)) for x, c in zip("xyz", q))
            )
            t = time.time()
            g = G.generate_voxel_grid(m, alignment=al, max_cells=LIM)
            shifts.append(info(g, time.time() - t))
        row[v] = orders
        row[v + "_shift"] = shifts
    json.dump(row, open(f"{sys.path[0]}/results/{k:02}.json", "w"))
    s = lambda L: (
        f"{min(x['wall'] for x in L)}..{max(x['wall'] for x in L)} h {min(x['h'] for x in L)}..{max(x['h'] for x in L)} {max(x['cells'] for x in L) / 1e6:.2f}M hid {sum('hidden_section_thickness_m' in x['warn'] for x in L)}"
    )
    print(
        f"{n} | exp {w}\n   main  {s(row['main'])} | shift {s(row['main_shift'])}\n   B     {s(row['B'])} | shift {s(row['B_shift'])}",
        flush=True,
    )
