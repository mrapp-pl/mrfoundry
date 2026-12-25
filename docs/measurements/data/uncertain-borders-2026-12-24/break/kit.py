import time,sys,json,numpy as np,itertools
from lib import *; from dataclasses import replace
from mrfoundry.analysis.edt_field import DistanceReference
S0=hs._split_at_narrowest_stretch
def mysplit(below):
    """The repo function, source-patched in one line only (independent of split.py)."""
    import inspect
    src=inspect.getsource(S0); a="grow(values >= step[-1])"; assert src.count(a)==1
    ns={}; exec(compile(src.replace(a,f"grow(values >= step[-1] - 2 * {below} * tolerance)"),"patched","exec"),hs.__dict__,ns); return ns["_split_at_narrowest_stretch"]
def run(fl,below):
    kept=[]; f=S0 if below==0 else mysplit(below)
    def s(*a): r=f(*a); kept.append(a); return r
    hs._split_at_narrowest_stretch=s
    try: a=hs.find_hot_spots(fl)
    finally: hs._split_at_narrowest_stretch=S0
    return a,kept
def centers(fl):
    g=fl.grid; i=np.argwhere(g.mask); return i,(np.asarray(g.origin_m)+(i+.5)*np.asarray(g.spacing_m))*1e3
def overlap(z0,X0,R0,fl,z1,R1):
    """count of voxels of pose 0 in every pair of zones, by moving their centers to pose 1"""
    g=fl.grid; P=(X0@R0@R1.T)/1e3; k=np.floor((P-np.asarray(g.origin_m))/np.asarray(g.spacing_m)).astype(int)
    ok=((k>=0)&(k<np.array(g.shape))).all(1); l=np.zeros(len(P),int); l[ok]=z1[tuple(k[ok].T)]
    M=np.zeros((z0.max()+1,z1.max()+1),int); np.add.at(M,(z0,l),1); return M[1:,1:]
def pieces(z):
    from scipy import ndimage
    return [int(ndimage.label(z==k,structure=np.ones((3,3,3)))[1]) for k in range(1,z.max()+1)]
