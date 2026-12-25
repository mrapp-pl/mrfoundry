import sys,numpy as np
from scipy.spatial.transform import Rotation
from mrfoundry.geometry import t0,SurfaceMesh
E=1e-3
def turned(m,seed):
    R=Rotation.random(random_state=seed).as_matrix(); return SurfaceMesh.from_arrays(np.asarray(m.vertices_m)@R.T,m.faces,merge_vertices=False)
def boxes(*b):
    m=t0.boxes_union_mesh([(tuple(v*E for v in lo),tuple(v*E for v in hi)) for lo,hi in b]); return SurfaceMesh.from_arrays(m.vertices,m.faces,merge_vertices=False)
def shapes():
    L=boxes(((0,0,0),(80,20,60)),((0,20,0),(20,80,60))); bar=boxes(((0,0,0),(21,21,160)))
    ball=t0.sphere(.03,3).mesh if hasattr(t0,"sphere") else None
    return {"turned bar 21 x 21 x 160":(turned(bar,3),.004,10.5),"L of two 20 mm walls, turned":(turned(L,5),.005,None),"thin plate 6 mm, turned":(turned(boxes(((0,0,0),(90,70,6))),7),.004,3.),
            "block 60 x 50 x 40 with a slot":(boxes(((0,0,0),(60,50,18)),((0,0,18),(27,50,40)),((33,0,18),(60,50,40))),.005,None),"ball 60 mm (facets)":(ball,.005,None)}
