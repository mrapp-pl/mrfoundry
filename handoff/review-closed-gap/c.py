import sys,math,time,numpy as np,trimesh
sys.path.insert(0,"WORKTREES/cutface/packages/mrf-workflow/tests")
import test_closed_gap_modulus as T
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.workflow.distance_analysis import analyze_casting_model
def exact(r,n,hole): # true round neck area approx by polygon n (hole side)
    return T._exact_modulus_m(r,n)
def join(parts,merge):
    o=np.cumsum([0]+[len(p.vertices) for p in parts[:-1]])
    return SurfaceMesh.from_arrays(np.concatenate([p.vertices for p in parts]),np.concatenate([p.faces+k for p,k in zip(parts,o)]),merge_vertices=merge)
bad=0
def go(r,n1,n2,turn,merge,hs):
    global bad
    m=join([T._plate_with_hole(r,n1),T._neck(r,n2,turn)],merge); e=exact(r,max(n1,n2),n1)
    for h in hs:
        try: x=analyze_casting_model(m,h)
        except Exception as ex: print(r,n1,n2,turn,merge,h,"ERR",str(ex)[:90]); continue
        q=x.modulus.modulus_m/e-1; w=T._warning(x); j=(w.value/e-1)*100 if w else None
        miss=(w is None and abs(q)>.02); off=(w is not None and abs(j)>2)
        flag="MISSED" if miss else ("JOINED-OFF" if off else "")
        sp=min(x.analysis.field.grid.spacing_m)*1e3 if hasattr(x.analysis.field,'grid') else h
        if flag or h is None: print(f"r{r*1e3:g} hole{n1} neck{n2} turn{turn} merge{merge} h{h} : M {q*100:+.1f}% joined {j if j is None else round(j,1)} {flag} {[v.quantity for v in x.warnings] if miss else ''}",flush=True)
def main():
    n=0
    for r in (.01,.02,.035):
      for n1,n2 in ((16,16),(24,24),(32,32),(64,64),(24,48),(48,24),(16,32),(32,40),(128,128),(8,8),(16,64)):
        for turn in ((0.5,.25) if n1==n2 else (0.,.3)):
          go(r,n1,n2,turn,True,(.005,.0025,.00125,.0008)); n+=4
    print("runs",n)
if __name__=="__main__": main()
