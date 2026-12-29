"""Block of 120 x 80 x 40 mm with two through holes. Fictitious casting. Needs about 10 GB for 10 mm holes."""

import sys
import time

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

radius_mm, wall_mm, orders = float(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
shape = BRepPrimAPI_MakeBox(120.0, 80.0, 40.0).Shape()
for x in (40.0, 40.0 + 2 * radius_mm + wall_mm):
    axis = gp_Ax2(gp_Pnt(x, 40, -1), gp_Dir(0, 0, 1))
    shape = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(axis, radius_mm, 50.0).Shape()).Shape()
BRepMesh_IncrementalMesh(shape, 0.1, False, 0.3, False)
points, faces = [], []
walk = TopExp_Explorer(shape, TopAbs_FACE)
while walk.More():
    face = TopoDS.Face(walk.Current())
    part = BRep_Tool.Triangulation_s(face, TopLoc_Location())
    turn = -1 if face.Orientation() == TopAbs_REVERSED else 1
    first = len(points) - 1
    points += [part.Node(i).Coord() for i in range(1, part.NbNodes() + 1)]
    for i in range(1, part.NbTriangles() + 1):
        faces.append([first + k for k in part.Triangle(i).Get()][::turn])
    walk.Next()
points, faces = np.array(points) * 1e-3, np.array(faces)
rng = np.random.default_rng(3)
for run in range(orders):
    order = np.arange(len(faces)) if run == 0 else rng.permutation(len(faces))
    start = time.perf_counter()
    found = generate_voxel_grid(SurfaceMesh.from_arrays(points, faces[order]))
    print(
        f"{np.prod(found.grid.shape) / 1e6:.1f} million cells, "
        f"{time.perf_counter() - start:.1f} s, thinnest wall {found.thinnest_wall_m * 1e3:.1f} mm"
    )
