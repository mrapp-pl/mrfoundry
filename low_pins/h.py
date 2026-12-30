import sys; sys.path.insert(0,'PINS_DIR')
import numpy as np, trimesh
from cad import *
from mrfoundry.mesh.narrow_places import *
import mrfoundry.mesh.narrow_places as npm
NEW='wt17' in npm.__file__
def inward(m):
    c=m.triangles_m; n=np.cross(c[:,1]-c[:,0],c[:,2]-c[:,0]); l=np.linalg.norm(n,axis=1)[:,None]; l[l==0]=1; return -n/l
def place(m,lim,sp=0.,threads=1):
    """lim, sp in mm"""
    kw={}
    if NEW: kw['spacing_m']=tuple(np.broadcast_to(np.array(sp)/1000,3).tolist())
    p=narrowest_place(m,lim/1000,inward(m),threads=threads,**kw)
    return None if p is None else (round(p.thickness_m*1000,4),tuple(round(x*1000,2) for x in p.center_m))
def turn(m,e,t=(0,0,0)):
    R=trimesh.transformations.euler_matrix(*e)[:3,:3]; return SurfaceMesh.from_arrays(m.vertices_m@R.T+np.array(t),m.faces)
