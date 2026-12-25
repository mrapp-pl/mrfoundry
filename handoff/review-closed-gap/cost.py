import time,resource,sys,threading,numpy as np,trimesh
import c
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.shell_gaps import closed_gap_area_m2
from mrfoundry.analysis.closed_gaps import closed_gap_warning
import mrfoundry.workflow.distance_analysis as D
def rss(): return int(open("/proc/self/statm").read().split()[1])*4096/2**20
def main():
    parts=[]
    # 5 balls nearly touching in sockets: concentric nested contact shells, 1e6 triangles
    mk=lambda r,cx,n:trimesh.creation.icosphere(subdivisions=6 if n==1 else 7,radius=r).apply_translation((cx,0,0))
    for k in range(5): 
        parts.append(mk(.03,k*.0601-.05,1))
    big=sum(len(p.faces) for p in parts)
    # contact: ball in cavity
    box=trimesh.creation.box(bounds=[(.25,-.05,-.05),(.35,.05,.05)]); h=mk(.03,.3,1); h.invert(); b=mk(.03,.3,1)
    b.apply_transform(trimesh.transformations.rotation_matrix(.006,(0,0,1),(.3,0,0)))
    parts+=[box,h,b]
    m=c.join(parts,False); print("faces",len(m.faces))
    orig=D.closed_gap_area_m2
    def timed(*a,**k):
        r0=rss(); peak=[r0]; stop=[0]
        def w():
            while not stop[0]: peak[0]=max(peak[0],rss()); time.sleep(.005)
        th=threading.Thread(target=w); th.start(); t=time.time(); v=orig(*a,**k); dt=time.time()-t; stop[0]=1; th.join()
        print(f"   closed_gap_area {v*1e4:.1f} cm2: {dt:.2f} s, +{peak[0]-r0:.0f} MB over {r0:.0f}"); return v
    D.closed_gap_area_m2=timed
    for h in (.0025,.001,.0006):
        t=time.time(); x=D.analyze_casting_model(m,h,parallel=4); print(h,"total",round(time.time()-t,1),"M",x.modulus.modulus_m*1e3,[w.quantity for w in x.warnings],"peak",resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024,flush=True)
if __name__=="__main__": main()
