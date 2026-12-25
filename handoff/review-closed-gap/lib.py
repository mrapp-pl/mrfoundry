import math,sys,time,warnings
from pathlib import Path
from OCP.BRepPrimAPI import *
from OCP.BRepAlgoAPI import *
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from OCP.gp import *
from mrfoundry.cad import write_step
from mrfoundry.cad.step_reader import StepReader
from mrfoundry.workflow.distance_analysis import analyze_casting_model
P=gp_Pnt
def cyl(r,z,h,turn=0.,x=0,y=0):
    s=BRepPrimAPI_MakeCylinder(gp_Ax2(P(x,y,z),gp_Dir(0,0,1)),r,h).Shape()
    t=gp_Trsf(); t.SetRotation(gp_Ax1(P(x,y,0),gp_Dir(0,0,1)),math.radians(turn)); return BRepBuilderAPI_Transform(s,t,True).Shape()
def hcyl(r,x0,L,z=0,y=0): return BRepPrimAPI_MakeCylinder(gp_Ax2(P(x0,y,z),gp_Dir(1,0,0)),r,L).Shape()
def ball(r,x=0,y=0,z=0,turn=0.):
    s=BRepPrimAPI_MakeSphere(P(x,y,z),r).Shape()
    if turn:
        t=gp_Trsf(); t.SetRotation(gp_Ax1(P(x,y,z),gp_Dir(1,.3,.2)),math.radians(turn)); s=BRepBuilderAPI_Transform(s,t,True).Shape()
    return s
def box(a,b): return BRepPrimAPI_MakeBox(P(*a),P(*b)).Shape()
def cut(a,b): return BRepAlgoAPI_Cut(a,b).Shape()
def fuse(a,b): return BRepAlgoAPI_Fuse(a,b).Shape()
def comp(*ss):
    c=TopoDS_Compound(); b=BRep_Builder(); b.MakeCompound(c)
    for s in ss: b.Add(c,s)
    return c
def props(s):
    g=GProp_GProps(); BRepGProp.SurfaceProperties_s(s,g); v=GProp_GProps(); BRepGProp.VolumeProperties_s(s,v); return v.Mass(),g.Mass()
def read(s,name="m"):
    p=Path(__file__).parent/f"{name}.step"; write_step(s,p,"AP214"); return StepReader().read(p,"mm")
def run(label,s,exact,hs,mesh=None,msg=False):
    """exact: shape or (V,A) of the truth"""
    V,A=props(exact) if not isinstance(exact,tuple) else exact
    m=mesh or read(s).mesh; M=V/A
    print(f"{label}: exact M {M*1e3:.2f}  A {A*1e4:.1f} faces {len(m.faces)}")
    for h in hs:
        t=time.time()
        try: x=analyze_casting_model(m,h)
        except Exception as e: print("  ",h,type(e).__name__,str(e)[:100]); continue
        q=x.modulus; w=[w for w in x.warnings if w.quantity=="modulus_without_closed_gaps"]
        j=f"WARN joined {w[0].value*1e3:.2f} ({(w[0].value/M-1)*100:+.1f}%)" if w else "-"
        print(f"  h {min(x.analysis.generated.grid.spacing_m)*1e3 if hasattr(x.analysis,'generated') else (h or 0)*1e3:.2f} M {q.modulus_m*1e3:.2f} ({(q.modulus_m/M-1)*100:+.1f}%) {j} | {[v.quantity for v in x.warnings if v not in w]} {time.time()-t:.1f}s",flush=True)
        if msg and w: print("    ",w[0].message)
