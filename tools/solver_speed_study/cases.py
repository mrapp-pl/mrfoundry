"""Voxel cases with invented materials for the second prototype."""
import sys; sys.path.insert(0,"packages/mrf-solid/tests")
import numpy as np
import test_solidification_solver as t
from mrfoundry.solid import *
from mrfoundry.solid.conditions import Adiabatic
M,R,S,C,K=1,2,3,4,5
D=t.density
def stay(p,v): return t.entry(p,v)
def alloy(k={200.:45.,1700.:28.,1750.:25.,1900.:25.},c={200.:500.,1700.:800.,1750.:850.,1900.:850.},rho=7000.,latent=2.5e5,frac={1700.:1.,1750.:0.},fam="cast_steel"):
    e=[D(rho),t.entry("latent_heat_j_per_kg",latent),t.entry("solid_fraction",{200.:1.,**frac,1900.:0.},basis="mass") if isinstance(frac,dict) else t.entry("melting_temperature_k",frac),t.entry("specific_heat_j_per_kg_k",c),t.entry("thermal_conductivity_w_per_m_k",k)]
    return t.material("fictitious_alloy",e,kind="alloy",family=fam,thermal_model="cp_latent")
def mold(name,k,c,rho): return t.material(name,[D(rho),t.entry("specific_heat_j_per_kg_k",c),t.entry("thermal_conductivity_w_per_m_k",k)],kind="mold")
def sand(f=1.): return mold("fictitious_sand",{200.:.8*f,800.:.6*f,1900.:1.4*f},{200.:800.,800.:1100.,1900.:1200.},1600.)
def chill(): return mold("fictitious_chill",{200.:48.,1000.:30.,1900.:28.},{200.:480.,1000.:700.,1900.:800.},7200.)
def core(): return mold("fictitious_sleeve",{200.:.25,1900.:.3},{200.:900.,1900.:1100.},500.)
def ifc(h=800.,hc=1500.): return [t.interface(h),t.interface(hc,"fictitious_chill","fictitious_contact_c"),t.interface(h,"fictitious_sleeve","fictitious_contact_k")]
FILL=InstantFill(pour_temperature_k=1800.,mold_temperature_k=300.)
def block(n,s,z=None):
    a=np.full([v+2*s for v in n],S); a[tuple(slice(s,s+v) for v in n)]=M; return a
def mats(al=None,sa=None,h=800.,hc=1500.): return t.by_id(al or alloy(),sa or sand(),chill(),core(),*ifc(h,hc))
def cases():
    b=block((20,15,10),11); yield "block",b,mats(),None
    a=b.copy(); a[31:35,13:24,11:21]=C; yield "chill at one end",a,mats(),None
    a=block((22,18,12),10); a[16:26,14:24,:]=np.where(a[16:26,14:24,:]==M,K,a[16:26,14:24,:]); yield "core through the casting",a,mats(),None
    a=np.full((36,34,30),S); a[10:26,10:24,8:16]=M; a[13:21,13:21,16:30]=R
    open_=OuterConditions({s:Adiabatic() for s in Side},open_metal=Convection(60.,300.,"invented")); yield "open riser",a,mats(),open_
    a=np.full((36,34,40),S); a[10:26,10:24,8:16]=M; a[13:21,13:21,20:32]=R; yield "riser that does not touch",a,mats(),None
    yield "narrow range, 5 K",b,mats(alloy(frac={1740.:1.,1745.:0.})),None
    yield "freezes at one temperature",b,mats(alloy(frac=1745.)),None
    yield "alloy conducts 4 times better",b,mats(alloy(k={200.:180.,1700.:112.,1750.:100.,1900.:100.},rho=4500.)),None
    yield "sand conducts 3 times better",b,mats(sa=sand(3.)),None
    yield "sand conducts 3 times worse",b,mats(sa=sand(1/3)),None
    # worst cases for the coupling
    yield "thin plate, 2 voxels, thick sand",block((24,24,2),12),mats(),None
    yield "thin plate, no contact resistance",block((24,24,2),12),mats(h=1e6,sa=sand(3.)),None
    a=np.full((44,36,36),S); a[10:22,12:24,12:24]=M; a[22:34,15:21,15:21]=M; a[8:10,14:22,14:22]=C; yield "hot spot beside a small chill",a,mats(),None
    a=np.full((26,30,24),S); a[2:22,8:22,7:17]=M
    yield "side held cold, 2 voxels of sand",a,mats(),OuterConditions({**{s:Adiabatic() for s in Side},Side.X_MIN:PrescribedTemperature(300.)})
