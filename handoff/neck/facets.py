import math,sys
from pathlib import Path
import numpy as np
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound
from OCP.gp import *
from mrfoundry.cad import write_step
from mrfoundry.cad.step_reader import StepReader
from mrfoundry.workflow.distance_analysis import analyze_casting_model
def cyl(r,z,h,turn=0.):
    s=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0,0,z),gp_Dir(0,0,1)),r,h).Shape()
    t=gp_Trsf(); t.SetRotation(gp_Ax1(gp_Pnt(0,0,0),gp_Dir(0,0,1)),math.radians(turn)); return BRepBuilderAPI_Transform(s,t,True).Shape()
def main():
  a,H,up=.1,.05,.05
  for r in (.01,.035):
    A=2*a*a+4*a*H+2*math.pi*r*up; V=a*a*H+math.pi*r*r*up; wall=2*math.pi*r*H
    for ang in (.5,.2,.1,.05,.02,.01):
      n=math.ceil(2*math.pi/ang)
      turn=math.degrees(ang)*.37
      c=TopoDS_Compound(); b=BRep_Builder(); b.MakeCompound(c)
      b.Add(c,BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-a/2,-a/2,0),gp_Pnt(a/2,a/2,H)).Shape(),cyl(r,-.01,H+.02)).Shape()); b.Add(c,cyl(r,0,H+up,turn))
      p=Path(__file__).parent/"f.step"; write_step(c,p,"AP214"); m=StepReader(angular_deflection_rad=ang).read(p,"mm")
      v=m.mesh.vertices_m; top=v[(v[:,2]>H+up-1e-9)]; k=len(np.unique(np.round(top,9),axis=0)); k-= (np.hypot(top[:,0],top[:,1])<1e-9).any()
      x=analyze_casting_model(m.mesh,.005); q=x.modulus
      print(f"r {r*1e3:g} sections {k} chord depth {r*(1-math.cos(math.pi/k))*1e6:.2f} um: area excess {(q.cooling_area_m2/A-1)*100:+.1f} % = {(q.cooling_area_m2-A)/wall:.2f} of the hole wall, modulus {(q.modulus_m/(V/A)-1)*100:+.1f} %; diagonal {m.mesh.diagonal_m*1e3:.0f} mm",flush=True)
if __name__=="__main__": main()
