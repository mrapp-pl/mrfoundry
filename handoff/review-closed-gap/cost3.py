import time,sys,c,numpy as np,trimesh,resource
import mrfoundry.workflow.distance_analysis as D
import mrfoundry.mesh.shell_gaps as G
import mrfoundry.geometry.material_surface as MS
def main():
    k=int(sys.argv[1]); kind=sys.argv[2]
    mk=lambda cx,n:trimesh.creation.icosphere(subdivisions=n,radius=.03).apply_translation((cx,0,0))
    if kind=="plain": parts=[mk(i*.0603,k) for i in range(3)]
    else:
        box=trimesh.creation.box(bounds=[(-.05,-.05,-.05),(.05,.05,.05)]); h=mk(0,k); h.invert(); b=mk(0,k)
        b.apply_transform(trimesh.transformations.rotation_matrix(.006,(0,0,1))); parts=[box,h,b]
    m=c.join(parts,False)
    o=MS.material_surface; n=[0,0.]
    def ms(*a,**kw):
        t=time.time(); r=o(*a,**kw); n[0]+=1; n[1]+=time.time()-t; return r
    for mod in list(sys.modules.values()):
        if getattr(mod,"material_surface",None) is o: mod.material_surface=ms
    cg=D.closed_gap_area_m2; e=[0]
    def cga(*a,**kw):
        t=time.time(); b=n[1]; r=cg(*a,**kw); e[0]=time.time()-t; e.append(n[1]-b); return r
    D.closed_gap_area_m2=cga
    t=time.time(); x=D.analyze_casting_model(m,.0015,parallel=2); T=time.time()-t
    print(kind,"faces",len(m.faces),f"total {T:.1f} s; closed gaps {e[0]:.1f} s (material_surface in it {e[1:]}) ; material_surface calls {n[0]} {n[1]:.1f}s; peak {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024} MB",x.timings_s,flush=True)
if __name__=="__main__": main()
