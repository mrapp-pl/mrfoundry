"""Shapes, poses and a run that keeps the arguments of the split. Lengths in mm in the shapes."""
import json, os, sys, time
import numpy as np
from scipy.spatial.transform import Rotation
from mrfoundry.analysis import hot_spots as hs
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

POSES = [(0, 0, 0), (0, 0, 2), (7, 11, 15), (25, -40, 33), (-61, 18, 77)]

def box(center, size):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    c, s = np.asarray(center, float), np.asarray(size, float) / 2
    return BRepPrimAPI_MakeBox(gp_Pnt(*map(float, c - s)), gp_Pnt(*map(float, c + s))).Shape()

def cyl(start, axis, r, length):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*map(float, start)), gp_Dir(*map(float, axis))), float(r), float(length)).Shape()

def cone(start, axis, r1, r2, length):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
    from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir
    return BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(*map(float, start)), gp_Dir(*map(float, axis))), float(r1), float(r2), float(length)).Shape()

def fuse(*parts):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    out = parts[0]
    for p in parts[1:]:
        out = BRepAlgoAPI_Fuse(out, p).Shape()
    return out

def cut(a, *tools):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    for t in tools:
        a = BRepAlgoAPI_Cut(a, t).Shape()
    return a

def mesh_mm(shape, deflection=0.1):
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    BRepMesh_IncrementalMesh(shape, deflection, False, 0.2, False)
    V, F, n = [], [], 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face(ex.Current()); loc = TopLoc_Location()
        t = BRep_Tool.Triangulation_s(f, loc); tr = loc.Transformation()
        for i in range(1, t.NbNodes() + 1):
            p = t.Node(i).Transformed(tr); V.append((p.X(), p.Y(), p.Z()))
        for i in range(1, t.NbTriangles() + 1):
            a, b, c = t.Triangle(i).Get()
            F.append((a + n - 1, c + n - 1, b + n - 1) if f.Orientation() == TopAbs_REVERSED else (a + n - 1, b + n - 1, c + n - 1))
        n += t.NbNodes(); ex.Next()
    V = np.round(np.array(V), 7); u, inv = np.unique(V, axis=0, return_inverse=True)
    F = inv.reshape(-1)[np.array(F)]
    F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])]
    import trimesh
    T = trimesh.Trimesh(u, F, process=False)
    assert T.is_watertight, "open mesh"
    return u, F, float(T.volume) / 1e3

def field_of(vf, pose, h_mm):
    R = Rotation.from_euler("xyz", pose, degrees=True).as_matrix()
    m = SurfaceMesh.from_arrays(vf[0] @ R.T / 1e3, vf[1], merge_vertices=False)
    return distance_field_m(generate_voxel_grid(m, h_mm / 1e3)), R

def analyze(field):
    """Analysis and the arguments of the split and of the undecided-metal search."""
    kept = {"split": [], "und": []}
    s0, u0 = hs._split_at_narrowest_stretch, hs._undecided_zones
    def s(*a):
        t = time.perf_counter(); r = s0(*a); kept["split"].append((a, r)); kept["t_split"] = time.perf_counter() - t; return r
    def u(*a):
        r = u0(*a); kept["und"].append((a, r)); return r
    hs._split_at_narrowest_stretch, hs._undecided_zones = s, u
    try:
        t = time.perf_counter(); a = hs.find_hot_spots(field); kept["t"] = time.perf_counter() - t
    finally:
        hs._split_at_narrowest_stretch, hs._undecided_zones = s0, u0
    return a, kept

def record(a, R):
    out = []
    for s in a.hot_spots:
        w = [x.value for x in s.warnings if x.quantity == hs.HOT_SPOT_UNDECIDED_VOLUME_QUANTITY]
        other = sorted({x.quantity for x in s.warnings} - {hs.HOT_SPOT_UNDECIDED_VOLUME_QUANTITY})
        out.append(dict(zone=s.zone, pos=[float(x) for x in np.asarray(s.position_m) @ R * 1e3], core=[float(x) for x in np.asarray(s.core_centroid_m) @ R * 1e3],
                        r=s.inscribed_radius_m * 1e3, prom=None if s.prominence_m is None else s.prominence_m * 1e3,
                        V=s.zone_volume_m3 * 1e6, warn=w[0] if w else None, other=other))
    return out
