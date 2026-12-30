"""Write the invented neck casting of the smoke run: ``python make_neck.py neck.step``.

Two touching bodies: a block of 105 x 105 x 50 mm with a through hole of 35 mm radius, and in the hole
a cylinder of the same radius, 100 mm high. Only the cylinder is turned, by 7 degrees about its own
axis, so that its facets do not match those of the hole. The thinnest metal is 17.5 mm, between the
hole and the sides of the block.
"""

import math
import sys

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Compound

axis = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
block = BRepPrimAPI_MakeBox(gp_Pnt(-52.5, -52.5, 0.0), gp_Pnt(52.5, 52.5, 50.0)).Shape()
hole = BRepPrimAPI_MakeCylinder(axis, 35.0, 50.0).Shape()
turn = gp_Trsf()
turn.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), math.radians(7.0))
neck = BRepBuilderAPI_Transform(
    BRepPrimAPI_MakeCylinder(axis, 35.0, 100.0).Shape(), turn, True
).Shape()

both = TopoDS_Compound()
builder = BRep_Builder()
builder.MakeCompound(both)
builder.Add(both, BRepAlgoAPI_Cut(block, hole).Shape())
builder.Add(both, neck)
writer = STEPControl_Writer()
writer.Transfer(both, STEPControl_AsIs)
writer.Write(sys.argv[1])
