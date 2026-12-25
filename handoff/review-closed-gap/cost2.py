import time,resource,threading,numpy as np,trimesh,c
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.shell_gaps import closed_gap_area_m2, shells_face_across_gap
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.shells import find_shells
def rss(): return int(open("/proc/self/statm").read().split()[1])*4096/2**20
def timed(name,f):
    r0=rss(); peak=[r0]; stop=[0]
    def w():
        while not stop[0]: peak[0]=max(peak[0],rss()); time.sleep(.005)
    th=threading.Thread(target=w); th.start(); t=time.time(); v=f(); dt=time.time()-t; stop[0]=1; th.join()
    print(f"  {name}: {dt:.2f} s, +{peak[0]-r0:.0f} MB (rss {r0:.0f})",flush=True); return v
def main():
    mk=lambda cx,n:trimesh.creation.icosphere(subdivisions=n,radius=.03).apply_translation((cx,0,0))
    parts=[mk(k*.0603,6) for k in range(4)]
    box=trimesh.creation.box(bounds=[(.25,-.05,-.05),(.35,.05,.05)]); h=mk(.3,7); h.invert(); b=mk(.3,7)
    b.apply_transform(trimesh.transformations.rotation_matrix(.006,(0,0,1),(.3,0,0)))
    m=c.join(parts+[box,h,b],False); print("faces",len(m.faces),flush=True)
    for sp in (.0025,.001,.0006):
        g=timed(f"grid {sp}",lambda:generate_voxel_grid(m,sp,thinnest_wall_m=.02,parallel=2)).grid
        st=timed("find_shells",lambda:find_shells(m)); su=timed("material_surface",lambda:material_surface(m,st))
        timed("shells_face_across_gap",lambda:shells_face_across_gap(m,st,su,sp*3**.5,sp,threads=2))
        a=timed("closed_gap_area (all)",lambda:closed_gap_area_m2(g,m,threads=2)); print("  area cm2",a*1e4,flush=True)
if __name__=="__main__": main()
