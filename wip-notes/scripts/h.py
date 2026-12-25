import numpy as np, sys, time, inspect
from scipy import ndimage
from scipy.spatial.transform import Rotation
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots, zone_moduli
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
PAR='parallel' in inspect.signature(find_hot_spots).parameters
POSES=[(0,0,0),(0,0,1),(1,2,3),(7,11,15),(25,-40,33),(0,45,0),(50,20,-10)]
def bx(*b):  # mm
    return t0.boxes_union_mesh([tuple(tuple(float(v)/1e3 for v in c) for c in q) for q in b])
def run(solid,pose,h=2.0,parallel=2,shift=None):
    turn=Rotation.from_euler('xyz',pose,degrees=True)
    v=turn.apply(np.asarray(solid.vertices))
    if shift is not None: v=v+np.asarray(shift)/1e3
    m=SurfaceMesh.from_arrays(v,np.asarray(solid.faces),merge_vertices=False)
    f=distance_field_m(generate_voxel_grid(m,h/1e3))
    t=time.time(); a=find_hot_spots(f,**({'parallel':parallel} if PAR else {})); t=time.time()-t
    g=a.field.grid
    idx=np.argwhere(g.mask)
    c=np.asarray(g.origin_m)+(idx+.5)*np.asarray(g.spacing_m)
    if shift is not None: c=c-np.asarray(shift)/1e3
    own=turn.inv().apply(c)*1e3
    z=a.zones[g.mask]
    pk=np.array([s.position_m for s in a.hot_spots])
    if shift is not None: pk=pk-np.asarray(shift)/1e3
    pk=turn.inv().apply(pk)*1e3
    # invariants
    S=np.ones((3,3,3))
    for s in a.hot_spots:
        n=ndimage.label(a.zones==s.zone,structure=S)[1]
        if n!=1: print('!! zone',s.zone,'parts',n)
        if a.zones[tuple(s.peak_index)]!=s.zone: print('!! peak outside zone')
    if (z<1).any(): print('!! unlabeled',(z<1).sum())
    mod=zone_moduli(a,m)
    V=np.array([x.volume_m3 for x in mod])*1e6; M=np.array([x.modulus_m for x in mod])*1e3
    if abs(V.sum()/(solid.volume*1e6)-1)>1e-6: print('!! volume',V.sum(),solid.volume*1e6)
    return dict(a=a,own=own,z=z,pk=pk,V=V,M=M,t=t,mesh=m,R=[s.inscribed_radius_m*1e3 for s in a.hot_spots])
def report(name,solid,poses=POSES,h=2.0,und=False):
    """match zones to the first pose by peak position"""
    rs=[run(solid,p,h) for p in poses]
    ref=max(rs,key=lambda r:len(r['pk']))['pk'] if 0 else rs[0]['pk']
    ref=ref[np.lexsort(np.round(ref).T)]
    print(f'## {name}',flush=True)
    A=[]
    for p,r in zip(poses,rs):
        d=np.linalg.norm(ref[:,None]-r['pk'][None],axis=2); j=d.argmin(1)
        ok=len(r['pk'])==len(ref) and len(set(j))==len(ref)
        w=[x.quantity for x in r['a'].warnings if 'undecided' in x.quantity]
        print(f"  {str(p):14} n={len(r['pk'])} V={np.round(r['V'][j],1)} M={np.round(r['M'][j],2)} R={np.round(np.array(r['R'])[j],2)} und={len(w)} t={r['t']:.1f}",flush=True)
        if ok: A.append((r['V'][j],r['M'][j]))
    V,M=(np.array([x[k] for x in A]) for k in (0,1))
    print(f"  => spread V {np.round(100*(V.max(0)/V.min(0)-1),1)} %  M {np.round(100*(M.max(0)/M.min(0)-1),1)} %",flush=True)
    return rs
