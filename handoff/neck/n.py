import math,sys
from pathlib import Path
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound
from OCP.gp import *
def main():
    from mrfoundry.cad import write_step
    from mrfoundry.cad.step_reader import StepReader
    from mrfoundry.workflow.distance_analysis import analyze_casting_model
    def cyl(r,z,h,turn=0.):
        s=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0,0,z),gp_Dir(0,0,1)),r,h).Shape()
        t=gp_Trsf(); t.SetRotation(gp_Ax1(gp_Pnt(0,0,0),gp_Dir(0,0,1)),math.radians(turn)); return BRepBuilderAPI_Transform(s,t,True).Shape()
    def comp(*ss):
        c=TopoDS_Compound(); b=BRep_Builder(); b.MakeCompound(c)
        for s in ss: b.Add(c,s)
        return c
    a,H,up=.1,.05,.05
    for r in (.01,.02,.035):
      for turn in (0.,7.):
        box=BRepPrimAPI_MakeBox(gp_Pnt(-a/2,-a/2,0),gp_Pnt(a/2,a/2,H)).Shape()
        s=comp(BRepAlgoAPI_Cut(box,cyl(r,-.01,H+.02)).Shape(),cyl(r,0,H+up,turn))
        p=Path(sys.argv[0]).parent/"n.step"; write_step(s,p,"AP214"); m=StepReader().read(p,"mm")
        A=2*a*a+4*a*H+2*math.pi*r*up; V=a*a*H+math.pi*r*r*up; hole=2*math.pi*r*H
        print(f"r {r*1e3:g} mm turn {turn:g}: exact A {A*1e4:.1f} V {V*1e6:.1f} M {V/A*1e3:.2f}; hole wall {hole*1e4:.1f}; import",[w.code.value for w in m.warnings],"faces",len(m.mesh.faces),{k:v for k,v in m.parameters.items() if 'defl' in k})
        for h in (None,.005,.0025,.00125):
            x=analyze_casting_model(m.mesh,h); q=x.modulus
            print(f"   h {x.analysis.generated.grid.max_spacing_m*1e3 if hasattr(x.analysis,'generated') else h} A {q.cooling_area_m2*1e4:.1f} ({(q.cooling_area_m2/A-1)*100:+.1f} %) V {q.volume_m3*1e6:.1f} M {q.modulus_m*1e3:.2f} ({(q.modulus_m/(V/A)-1)*100:+.1f} %)",[w.quantity for w in x.warnings],flush=True)
if __name__=="__main__": main()
