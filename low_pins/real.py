"""real.py PKL OUT PART/PARTS CELLS: automatic grid with the code of the worktree it runs in."""
import sys,json,pickle,time
from mrfoundry.geometry import SurfaceMesh; from mrfoundry.mesh import generate_voxel_grid
p,n=map(int,sys.argv[3].split('/')); out=open(sys.argv[2],'a')
for i,row in enumerate(pickle.load(open(sys.argv[1],'rb'))):
    if i%n!=p: continue
    g,name,v,f=row[:4]; m=SurfaceMesh.from_arrays(v,f,merge_vertices=False); t=time.perf_counter()
    try:
        q=generate_voxel_grid(m,max_cells=int(float(sys.argv[4])))
        r=dict(grid=[list(q.grid.spacing_m),list(q.grid.shape),repr(q.wall_estimate),q.estimate_stable,repr(q.thinnest_wall_m)],unc=repr(q.thinnest_wall_uncertainty_m),w=[(x.quantity,x.value,x.message) for x in q.warnings])
    except Exception as e: r=dict(error=repr(e)[:200])
    r.update(i=i,group=g,name=name,feat=row[4] if len(row)>4 else None,s=time.perf_counter()-t)
    out.write(json.dumps(r,default=float)+'\n'); out.flush()
