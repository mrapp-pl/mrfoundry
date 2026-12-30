"""python study.py OUT part/of [gaps]: 8 shapes x gaps x 3 poses. mm."""
import sys,time,json,resource,numpy as np,trimesh
from scipy.spatial.transform import Rotation
from mrfoundry.geometry import SurfaceMesh,t0
from mrfoundry.workflow import analyze_casting_model
from mrfoundry.workflow.hot_spots import analyze_hot_spots
from mrfoundry.analysis.feeding import feeding_routes
C=trimesh.creation
def cyl(x,y,z,d,h,axis='z'):
    c=C.cylinder(d/2,h,sections=48)
    if axis=='x': c.apply_transform(trimesh.transformations.rotation_matrix(np.pi/2,[0,1,0]))
    c.apply_translation((x,y,z)); return c
def box(a,b): return C.box(bounds=[a,b])
def union(bs):
    m=t0.boxes_union_mesh([(tuple(x*1e-3 for x in a),tuple(x*1e-3 for x in b)) for a,b in bs])
    return trimesh.Trimesh(np.asarray(m.vertices)*1e3,m.faces,process=False)
def shape(n,g):
    """bodies; the ones after the first are risers"""
    if n=='plate2': return [box([0,0,0],[240,120,30])]+[cyl(x,60,30+g+35,60,70) for x in (60,180)]
    if n=='step2': return [union([((0,0,0),(120,100,60)),((120,0,0),(240,100,25))]),cyl(60,50,60+g+45,70,90),cyl(190,50,25+g+25,40,50)]
    if n=='block1': return [box([0,0,0],[100,80,50]),cyl(50,40,50+g+40,60,80)]
    if n=='side1': return [box([0,0,0],[160,80,40]),box([160+g,20,0],[210+g,60,70])]
    if n=='tee1': return [union([((0,0,0),(200,80,20)),((90,0,20),(110,80,90))]),cyl(100,40,90+g+30,50,60)]
    if n=='disk1': return [cyl(0,0,20,200,40),cyl(0,0,40+g+40,80,80)]
    if n=='thin2': return [box([0,0,0],[220,120,8]),cyl(55,60,8+g+20,40,40),cyl(165,60,8+g+20,40,40)]
    if n=='pad1': return [box([0,0,0],[90,90,6]),box([0,0,6+g],[90,90,56+g])]
SH=['plate2','step2','block1','side1','tee1','disk1','thin2','pad1']
GAPS=[float(x) for x in sys.argv[3].split(',')] if len(sys.argv)>3 else [0,.05,.1,.2,.5,1]
POSE=[None,Rotation.from_euler('xyz',[17,31,43],degrees=True),Rotation.from_euler('xyz',[0,0,30],degrees=True)]
out=open(sys.argv[1],'a'); k,n=map(int,sys.argv[2].split('/'))
jobs=[(s,g,p) for g in GAPS for s in SH for p in range(3)]
for i,(s,g,p) in enumerate(jobs):
    if i%n!=k: continue
    parts=shape(s,g); m=trimesh.util.concatenate(parts); v=np.asarray(m.vertices)
    R=POSE[p] or Rotation.identity(); v=R.apply(v); M=SurfaceMesh.from_arrays(v*1e-3,m.faces)
    r={'s':s,'g':g,'p':p}; t=time.perf_counter()
    try:
        a=analyze_casting_model(M); r['t1']=time.perf_counter()-t; d=a.analysis; gr=d.grid
        r.update(h=gr.max_spacing_m*1e3,M=gr.cell_count/1e6,wall=d.thinnest_wall_m and d.thinnest_wall_m*1e3,unc=d.thinnest_wall_uncertainty_m and d.thinnest_wall_uncertainty_m*1e3,mod=a.modulus.modulus_m*1e3,first=a.first_grid is not None,w=[(w.quantity,w.message) for w in a.warnings])
        h=analyze_hot_spots(a,M); boxes=[(q.bounds[0]-1e-6,q.bounds[1]+1e-6) for q in parts[1:]]
        zs=[]
        for z in h.zones:
            x=R.inv().apply(np.array(z.position_m)*1e3); inr=any(np.all(x>=lo-.5*r['h'])and np.all(x<=hi+.5*r['h']) for lo,hi in boxes)
            zs.append(dict(x=[round(float(q),2) for q in x],r=z.inscribed_radius_m*1e3,m=z.modulus_m and z.modulus_m*1e3,ris=bool(inr)))
        r['z']=zs; ris=[z.zone for z,q in zip(h.zones,zs) if q['ris']]
        f=feeding_routes(h.hot_spots,ris)
        r['routes']=[dict(fed=q.riser_zone is not None,b=q.bottleneck_radius_m and q.bottleneck_radius_m*1e3,d=q.max_deficit_m*1e3,gaps=len(q.gaps),apart=q.kept_apart is not None) for q in f.routes]
        r['rgaps']=len(f.riser_gaps); r['hw']=[w.quantity for w in h.warnings]; r['fw']=[w.quantity for w in f.warnings]
    except Exception as e: r['err']=repr(e)[:300]
    r['t']=time.perf_counter()-t; r['gb']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1048576
    print(json.dumps(r),file=out,flush=True)
