"""Guard of the waist rule on shapes it was not set with. Args: group."""

import sys, time, math, numpy as np, trimesh
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeCone
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid


def tess(shape):
    BRepMesh_IncrementalMesh(shape, 0.1, False, 0.3, False)
    P, F = [], []
    w = TopExp_Explorer(shape, TopAbs_FACE)
    while w.More():
        f = TopoDS.Face(w.Current()) if hasattr(TopoDS, "Face") else TopoDS.Face_s(w.Current())
        L = TopLoc_Location()
        t = BRep_Tool.Triangulation_s(f, L)
        T = L.Transformation()
        s = -1 if f.Orientation() == TopAbs_REVERSED else 1
        o = len(P) - 1
        P += [t.Node(i).Transformed(T).Coord() for i in range(1, t.NbNodes() + 1)]
        F += [[o + k for k in t.Triangle(i).Get()][::s] for i in range(1, t.NbTriangles() + 1)]
        w.Next()
    P, i = np.unique(np.round(np.array(P), 6), axis=0, return_inverse=True)
    F = i.ravel()[np.array(F)]
    return P, F[[len(set(f)) == 3 for f in F.tolist()]]


def hull(p):
    h = trimesh.convex.convex_hull(np.array(p, float))
    return np.asarray(h.vertices), np.asarray(h.faces)


def wedge(deg, slope):  # edge along z, ends rise toward the edge
    x = 50.0
    y = x * math.tan(math.radians(deg) / 2)
    return hull(
        [(0, 0, -slope * x), (x, -y, 0), (x, y, 0), (0, 0, 60 + slope * x), (x, -y, 60), (x, y, 60)]
    )


box = lambda *a: BRepPrimAPI_MakeBox(gp_Pnt(*a[:3]), gp_Pnt(*a[3:])).Shape()
cyl = lambda p, d, r, h: BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*p), gp_Dir(*d)), r, h).Shape()
cut = lambda a, b: BRepAlgoAPI_Cut(a, b).Shape()
fuse = lambda a, b: BRepAlgoAPI_Fuse(a, b).Shape()


def wire(pts):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace

    m = BRepBuilderAPI_MakePolygon()
    for p in pts:
        m.Add(gp_Pnt(*map(float, p)))
    m.Close()
    return BRepBuilderAPI_MakeFace(m.Wire()).Face()


def prism(pts, v):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    return BRepPrimAPI_MakePrism(wire(pts), gp_Vec(*map(float, v))).Shape()


def drafted(deg):
    d = 24 * math.tan(math.radians(deg))
    a = 4 + d
    return tess(
        fuse(
            box(0, -30, -20, 80, 30, 20),
            prism([(0, -a, 20), (0, a, 20), (0, 4, 44), (0, -4, 44)], (80, 0, 0)),
        )
    )


def evenly():
    return tess(
        prism(
            [(0, -10, 0), (50, -4, 0), (100, -10, 0), (100, 10, 0), (50, 4, 0), (0, 10, 0)],
            (0, 0, 60),
        )
    )


# name: (mesh, true wall or None=must warn/any, orientations)
G = dict(
    wedges={f"wedge{d} end{e}": (wedge(d, e), None) for d in (45, 60, 80) for e in (0.3, 0.6)},
    sharp={f"wedge{d} end{e}": (wedge(d, e), None) for d in (20, 30) for e in (0.3, 0.6)},
    tips={
        "cone 60 deg": (tess(BRepPrimAPI_MakeCone(30.0, 0.0, 52.0).Shape()), None),
        "pyramid": (
            hull([(-20, -20, 0), (20, -20, 0), (20, 20, 0), (-20, 20, 0), (0, 0, 45)]),
            None,
        ),
        "cone cut 5 mm": (tess(BRepPrimAPI_MakeCone(30.0, 2.5, 50.0).Shape()), None),
    },
    walls={
        "rib draft 1": (drafted(1), 8.0),
        "rib draft 3": (drafted(3), 8.0),
        "evenly thicker": (evenly(), 8.0),
        "oblique hole 7": (
            tess(cut(box(0, 0, 0, 100, 80, 40), cyl((15, 40, -20), (0.0, 0.35, 1.0), 8.0, 90.0))),
            7.0,
        ),
        "crossing holes 8": (
            tess(
                cut(
                    cut(box(0, 0, 0, 100, 80, 60), cyl((50, 40, -1), (0, 0, 1), 10, 70)),
                    cyl((50 - 10 - 8 - 9, -1, 30), (0, 1, 0), 9, 90),
                )
            ),
            8.0,
        ),
        "blind hole 6": (
            tess(cut(box(0, 0, 0, 80, 80, 40), cyl((40, 40, 6), (0, 0, 1), 14, 40))),
            6.0,
        ),
        "neck 12": (
            tess(
                fuse(
                    fuse(box(0, 0, 0, 40, 40, 40), box(55, 0, 0, 95, 40, 40)),
                    cyl((30, 20, 20), (1, 0, 0), 6, 35),
                )
            ),
            12.0,
        ),
    },
)
rng = np.random.default_rng(7)
turns = [np.eye(3)] + [
    trimesh.transformations.random_rotation_matrix(rng.random(3))[:3, :3] for _ in range(100)
]
n = int(sys.argv[2])
t0 = time.time()
print("shape | true | runs | wrong, no warning | wrong, warning | right | wall min..max mm | s")
for name, ((P, F), true) in G[sys.argv[1]].items():
    t = time.time()
    silent = warned = right = 0
    W = []
    S = []
    for R in turns[:n]:
        r = generate_voxel_grid(SurfaceMesh.from_arrays(P @ R.T * 1e-3, F), max_cells=400_000)
        w = r.thinnest_wall_m
        W.append(w * 1e3 if w else float("nan"))
        u = r.thinnest_wall_uncertainty_m or 2 * r.grid.max_spacing_m
        if true is not None and w and abs(w * 1e3 - true) <= u * 1e3:
            right += 1
        elif r.warnings:
            warned += 1
        else:
            silent += 1
        if not r.warnings and w:
            S.append(w * 1e3)
    print(
        f"{name} | {true} | {n} | {silent} | {warned} | {right} | {np.nanmin(W):.1f}..{np.nanmax(W):.1f} | without warning min {min(S, default=0):.1f} | {time.time() - t:.0f}",
        flush=True,
    )
