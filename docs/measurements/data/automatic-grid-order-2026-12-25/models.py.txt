from lib import *
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox as Box,
    BRepPrimAPI_MakeCylinder as Cyl,
    BRepPrimAPI_MakeSphere as Sph,
    BRepPrimAPI_MakePrism as Pr,
    BRepPrimAPI_MakeRevol as Rev,
    BRepPrimAPI_MakeCone as Cone,
)
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse as Fu, BRepAlgoAPI_Cut as Cu
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakePolygon as Pol,
    BRepBuilderAPI_MakeFace as Fa,
    BRepBuilderAPI_Transform as Tr,
)
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_FACE, TopAbs_EDGE, TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.TopLoc import TopLoc_Location
from OCP.BRep import BRep_Tool
from OCP.gp import gp_Pnt, gp_Vec, gp_Ax1, gp_Ax2, gp_Dir, gp_Trsf
from OCP.BRepAdaptor import BRepAdaptor_Curve

P = gp_Pnt


def box(a, b):
    return Box(P(*a), P(*b)).Shape()


def cyl(p, r, h, d=(0, 0, 1)):
    return Cyl(gp_Ax2(P(*p), gp_Dir(*d)), r, h).Shape()


def fuse(*s):
    r = s[0]
    for x in s[1:]:
        r = Fu(r, x).Shape()
    u = ShapeUpgrade_UnifySameDomain(r, True, True, True)
    u.Build()
    return u.Shape()


def cut(a, *s):
    for x in s:
        a = Cu(a, x).Shape()
    return a


def poly(pts):
    p = Pol()
    [p.Add(P(*q)) for q in pts]
    p.Close()
    return Fa(p.Wire()).Face()


def prism(pts, v):
    return Pr(poly(pts), gp_Vec(*v)).Shape()


def rev(pts):
    return Rev(poly([(x, 0, z) for x, z in pts]), gp_Ax1(P(0, 0, 0), gp_Dir(0, 0, 1))).Shape()


def fillet(s, r, sel):
    f = BRepFilletAPI_MakeFillet(s)
    x = TopExp_Explorer(s, TopAbs_EDGE)
    seen = []
    while x.More():
        e = TopoDS.Edge(x.Current())
        x.Next()
        if any(e.IsSame(o) for o in seen):
            continue
        seen.append(e)
        c = BRepAdaptor_Curve(e)
        q = c.Value((c.FirstParameter() + c.LastParameter()) / 2)
        if sel(q.X(), q.Y(), q.Z()):
            f.Add(r, e)
    return f.Shape()


def turn(s, ang=0.4, ax=(1, 2, 3)):
    t = gp_Trsf()
    t.SetRotation(gp_Ax1(P(0, 0, 0), gp_Dir(*ax)), ang)
    return Tr(s, t, True).Shape()


def tess(s, defl=0.1, ang=0.3):
    BRepMesh_IncrementalMesh(s, defl, False, ang, False)
    V = []
    F = []
    n = 0
    e = TopExp_Explorer(s, TopAbs_FACE)
    while e.More():
        f = TopoDS.Face(e.Current())
        L = TopLoc_Location()
        t = BRep_Tool.Triangulation_s(f, L)
        T = L.Transformation()
        for i in range(1, t.NbNodes() + 1):
            p = t.Node(i).Transformed(T)
            V.append((p.X(), p.Y(), p.Z()))
        for i in range(1, t.NbTriangles() + 1):
            a, b, c = t.Triangle(i).Get()
            F.append((a, c, b) if f.Orientation() == TopAbs_REVERSED else (a, b, c))
            F[-1] = tuple(n + k - 1 for k in F[-1])
        n += t.NbNodes()
        e.Next()
    return sm(np.array(V) * 1e-3, F)


def shapes():
    D = {}
    D["box"] = box((0, 0, 0), (100, 60, 40))
    D["plate"] = box((0, 0, 0), (200, 150, 10))
    D["turned plate"] = turn(D["plate"])
    D["L"] = fuse(box((0, 0, 0), (100, 60, 12)), box((0, 0, 0), (12, 60, 80)))
    D["L 10/30"] = fuse(box((0, 0, 0), (100, 60, 10)), box((0, 0, 0), (30, 60, 80)))
    D["T"] = fuse(box((0, 0, 0), (120, 60, 15)), box((52, 0, 0), (68, 60, 70)))
    D["T thin rib"] = fuse(box((0, 0, 0), (120, 60, 30)), box((56, 0, 30), (64, 60, 70)))
    D["X"] = fuse(box((0, 0, 44), (100, 50, 56)), box((44, 0, 0), (56, 50, 100)))
    b = fuse(box((0, 0, 0), (120, 80, 30)), box((55, 0, 30), (65, 80, 60)))
    D["rib"] = b
    D["rib fillet"] = fillet(
        b, 5, lambda x, y, z: abs(z - 30) < 0.01 and abs(y - 40) < 1 and 50 < x < 70
    )
    D["short rib 5mm"] = fuse(box((0, 0, 0), (120, 80, 30)), box((55, 0, 30), (65, 80, 35)))
    D["short rib 8x15 end"] = fuse(box((0, 0, 0), (120, 80, 30)), box((55, 30, 30), (63, 50, 45)))
    D["draft rib"] = fuse(
        box((0, 0, 0), (120, 80, 30)),
        prism([(52, 0, 30), (68, 0, 30), (64, 0, 70), (56, 0, 70)], (0, 80, 0)),
    )
    D["draft plate"] = prism([(0, 0, 0), (100, 0, 0), (95, 0, 25), (5, 0, 25)], (0, 80, 0))
    D["taper wall 20-40"] = prism([(0, 0, 0), (40, 0, 0), (30, 0, 120), (10, 0, 120)], (0, 80, 0))
    D["wedge 20deg"] = prism([(0, 0, 0), (100, 0, 0), (100, 0, 36.4)], (0, 60, 0))
    D["chamfer block"] = prism(
        [(0, 0, 0), (80, 0, 0), (80, 0, 30), (70, 0, 40), (0, 0, 40)], (0, 60, 0)
    )
    D["cylinder"] = cyl((0, 0, 0), 25, 100)
    D["disk"] = cyl((0, 0, 0), 80, 20)
    D["tube"] = cut(cyl((0, 0, 0), 40, 80), cyl((0, 0, -1), 25, 90))
    D["stepped shaft"] = rev(
        [(0, 0), (40, 0), (40, 40), (25, 40), (25, 100), (15, 100), (15, 140), (0, 140)]
    )
    D["flanged hub"] = cut(
        rev([(0, 0), (80, 0), (80, 20), (35, 20), (30, 70), (0, 70)]), cyl((0, 0, -1), 12, 90)
    )
    D["wheel"] = rev(
        [
            (10, 0),
            (30, 0),
            (30, 15),
            (70, 15),
            (70, 0),
            (90, 0),
            (90, 50),
            (70, 50),
            (70, 30),
            (30, 30),
            (30, 50),
            (10, 50),
        ]
    )
    D["neck"] = rev([(0, 0), (40, 0), (40, 40), (25, 46), (25, 50), (40, 56), (40, 96), (0, 96)])
    D["groove shaft"] = rev(
        [(0, 0), (30, 0), (30, 40), (22, 40), (22, 46), (30, 46), (30, 100), (0, 100)]
    )
    D["sphere"] = Sph(40).Shape()
    D["cone"] = Cone(50, 20, 60).Shape()
    D["box round edges"] = fillet(D["box"], 8, lambda x, y, z: True)
    D["cast bracket"] = fuse(
        fillet(
            fuse(box((0, 0, 0), (150, 80, 20)), box((0, 0, 0), (25, 80, 100))),
            4,
            lambda x, y, z: abs(x - 25) < 0.01 and abs(z - 20) < 0.01,
        ),
        prism([(20, 35, 15), (95, 35, 15), (20, 35, 85)], (0, 10, 0)),
    )
    D["bolt plate"] = cut(
        box((0, 0, 0), (150, 100, 25)),
        *[cyl((x, y, -1), 8, 30) for x in (20, 130) for y in (20, 80)],
    )
    D["hole near edge"] = cut(box((0, 0, 0), (100, 80, 40)), cyl((15, 40, -1), 8, 50))
    D["pocket thin floor"] = cut(box((0, 0, 0), (120, 120, 50)), box((50, 50, 6), (70, 70, 51)))
    D["I"] = fuse(
        box((0, 0, 0), (80, 80, 30)), box((34, 0, 30), (46, 80, 60)), box((0, 0, 60), (80, 80, 90))
    )
    D["turned rib fillet"] = turn(D["rib fillet"])
    D["turned draft"] = turn(D["draft rib"])
    D["turned neck"] = turn(D["neck"])
    D["turned bracket"] = turn(D["cast bracket"])
    return D


def joined(*ms):
    V = []
    F = []
    n = 0
    for m in ms:
        V.append(m.vertices_m)
        F.append(m.faces + n)
        n += len(m.vertices_m)
    return sm(np.concatenate(V), np.concatenate(F))


def models():
    D = {}
    for k, s in shapes().items():
        try:
            D[k] = tess(s)
        except Exception as e:
            print("SKIP", k, repr(e))
    inv = lambda m: sm(m.vertices_m, m.faces[:, ::-1])
    D["web 6mm"] = web(0.006)
    D["web 3mm"] = web(0.003)
    D["wedge"] = wedge()
    D["void box"] = joined(D["box"], inv(tess(box((20, 20, 14), (80, 40, 26)))))
    D["two bodies"] = joined(D["box"], tess(box((120, 0, 0), (160, 60, 40))))
    D["overlap"] = joined(D["box"], tess(box((80, 20, 10), (180, 40, 30))))
    D["overlap turned"] = joined(
        tess(turn(shapes()["box"])), tess(turn(box((80, 20, 10), (180, 40, 30))))
    )
    D["riser on box"] = joined(D["box"], tess(cyl((50, 30, 40), 20, 50)))
    return D
