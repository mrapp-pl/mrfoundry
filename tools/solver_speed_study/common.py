import pickle,sys,time
from pathlib import Path
import numpy as np
S=Path("study_data")
import mrfoundry.workflow.solidification as W
from mrfoundry.core.profile import ProfileResolver,load_profile
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.solid import RunSettings,NativeUpdateStep
from mrfoundry.workflow.gating import SourcedValue as SV
P=S/"aud/whole/profile"
SET={n:(v,f) for n,v,f in pickle.load(open(S/"sol8/set.pkl","rb"))}
# spacings of the cell budget (branch feat/solidify-cell-budget)
H={"box":1.8518518518518519e-3,"neck":2.161490123245008e-3,"flanged hub":2.6662513424986627e-3}
def prepare(name,step,h=None,end=900.,obs=(),sf=None):
    v,f=SET[name]; m=SurfaceMesh.from_arrays(v,f,merge_vertices=False)
    return W.prepare_solidification(m,W.SolidificationInputs(settings=RunSettings(end_time_s=end,stop_when_solid=True,safety_factor=sf),alloy_id="alloy",sand_material="sand",pour_temperature_k=SV(1800.0,("Fake2000",)),mold_temperature_k=SV(300.0,("Fake2000",)),sand_thickness_m=.04,spacing_m=h or H[name]*1.0000001),resolver=ProfileResolver(load_profile(P,public_materials_dir=P/"materials")),update_step=step)
