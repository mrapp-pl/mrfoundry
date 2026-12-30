import numpy as np
from OCP.gp import gp_Pnt,gp_Dir,gp_Ax2,gp_Vec
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox,BRepPrimAPI_MakeCylinder,BRepPrimAPI_MakeCone,BRepPrimAPI_MakePrism
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse,BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon,BRepBuilderAPI_MakeFace
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_FACE,TopAbs_EDGE,TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.TopLoc import TopLoc_Location
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from mrfoundry.geometry import SurfaceMesh
def box(l,h): return BRepPrimAPI_MakeBox(gp_Pnt(*map(float,l)),gp_Pnt(*map(float,h))).Shape()
def cone(at,r1,r2,h):
    ax=gp_Ax2(gp_Pnt(*map(float,at)),gp_Dir(0,0,1))
    return (BRepPrimAPI_MakeCylinder(ax,r1,h) if abs(r1-r2)<1e-9 else BRepPrimAPI_MakeCone(ax,r1,r2,h)).Shape()
def wire(P,z):
    w=BRepBuilderAPI_MakePolygon()
    for x,y in P: w.Add(gp_Pnt(float(x),float(y),float(z)))
    w.Close(); return w.Wire()
def loft(P,Q,z0,z1):
    t=BRepOffsetAPI_ThruSections(True,True); t.AddWire(wire(P,z0)); t.AddWire(wire(Q,z1)); t.Build(); return t.Shape()
def prism(P,z0,z1):
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire(P,z0)).Face(),gp_Vec(0,0,float(z1-z0))).Shape()
def inset(P,d):
    P=np.array(P,float); E=np.roll(P,-1,0)-P; n=np.c_[-E[:,1],E[:,0]]/np.linalg.norm(E,axis=1)[:,None]
    return np.array([np.linalg.solve([n[i-1],n[i]],[n[i-1]@P[i]+d,n[i]@P[i]+d]) for i in range(len(P))])
def fuse(*s):
    r=s[0]
    for q in s[1:]: r=BRepAlgoAPI_Fuse(r,q).Shape()
    u=ShapeUpgrade_UnifySameDomain(r,True,True,False); u.Build(); return u.Shape()
def cut(a,*s):
    for q in s: a=BRepAlgoAPI_Cut(a,q).Shape()
    return a
def fillet(s,r,where):
    """Round every edge whose middle and ends satisfy where(points (3,3))."""
    f=BRepFilletAPI_MakeFillet(s); e=TopExp_Explorer(s,TopAbs_EDGE); seen=[]; n=0
    while e.More():
        E=TopoDS.Edge(e.Current()); e.Next()
        if any(E.IsSame(x) for x in seen): continue
        seen.append(E); c=BRepAdaptor_Curve(E); t=np.linspace(c.FirstParameter(),c.LastParameter(),3)
        p=np.array([[c.Value(x).X(),c.Value(x).Y(),c.Value(x).Z()] for x in t])
        if where(p): f.Add(r,E); n+=1
    assert n; return f.Shape()
def mesh(s,defl=.05,ang=.3):
    BRepMesh_IncrementalMesh(s,defl,False,ang,True); V=[];F=[];k=0; e=TopExp_Explorer(s,TopAbs_FACE)
    while e.More():
        f=TopoDS.Face(e.Current()); e.Next(); L=TopLoc_Location(); t=BRep_Tool.Triangulation_s(f,L); T=L.Transformation()
        for i in range(1,t.NbNodes()+1): p=t.Node(i).Transformed(T); V.append((p.X(),p.Y(),p.Z()))
        for i in range(1,t.NbTriangles()+1):
            a,b,c=t.Triangle(i).Get(); F.append((a-1+k,c-1+k,b-1+k) if f.Orientation()==TopAbs_REVERSED else (a-1+k,b-1+k,c-1+k))
        k+=t.NbNodes()
    V=np.array(V); key=np.round(V*1e6).astype(np.int64); _,first,inv=np.unique(key,axis=0,return_index=True,return_inverse=True); F=inv.ravel()[np.array(F)]
    F=F[(F[:,0]!=F[:,1])&(F[:,1]!=F[:,2])&(F[:,0]!=F[:,2])]
    m=SurfaceMesh.from_arrays(V[first]/1000,F); assert m.is_watertight; return m
def pin(sec,w,h,draft=0,foot=0,top=0,base=(100,100,50),ln=5.0):
    """sec: square, rib (ln x w), hex, round. w = width at the foot; draft in degrees."""
    B=box((-base[0]/2,-base[1]/2,0),(base[0]/2,base[1]/2,base[2])); d=h*np.tan(np.radians(draft)); z=base[2]
    if sec=='round': p=cone((0,0,z),w/2,w/2-d,h)
    else:
        if sec=='hex': a=np.radians(np.arange(6)*60+30); P=np.c_[np.cos(a),np.sin(a)]*w/np.sqrt(3)
        else: x=(ln*w if sec=='rib' else w)/2; P=np.array([(-x,-w/2),(x,-w/2),(x,w/2),(-x,w/2)])
        p=loft(P,inset(P,d),z,z+h) if draft else prism(P,z,z+h)
    s=fuse(B,p)
    lim=base[0]/2-1e-6
    if foot: s=fillet(s,foot,lambda q:np.all(abs(q[:,2]-z)<1e-6) and np.all(np.abs(q[:,:2])<lim))
    if top: s=fillet(s,top,lambda q:np.all(abs(q[:,2]-z-h)<1e-6))
    return s
