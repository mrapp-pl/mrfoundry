"""Joint test of two warning rules (#2480), block half: 3D casting block, neck (half of the cases) and block riser.
Fictitious materials. Sizes in units u, sand around, all sides adiabatic. Material by voxel center.
usage: blocks3.py SET PART PARTS"""
import sys,math,time,json,os,numpy as np
import solid_convergence_study as st
from solid_convergence_study import radial
from margin_does_not_fit import lu,T_
from mrfoundry.geometry import SurfaceMesh,t0 as T0
from mrfoundry.mesh import MaterialDomain,DEFAULT_ALIGNMENT,generate_voxel_grid
from mrfoundry.solid import Side,NativeUpdateStep
SEED={"try":901,"joint":4417}; DRAWS={"try":40,"joint":400}; WANTED={"try":4,"joint":60}; FAR=25.; REF=2; MAX_SAND=12
def materials(rng):
    pour=rng.uniform(950,1850); fr=rng.uniform(10,250); sup=rng.uniform(20,150); liq=pour-sup; sol=liq-fr
    metal=radial.Medium(density_kg_per_m3=lu(rng,2500,8000),temperature_k=(300.,sol,liq,pour),specific_heat_j_per_kg_k=tuple(lu(rng,450,1100) for _ in range(4)),conductivity_w_per_m_k=tuple(lu(rng,15,180) for _ in range(4)),latent_heat_j_per_kg=lu(rng,150e3,450e3),solidus_k=sol,liquidus_k=liq)
    kb=lu(rng,.4,1.5); k=(kb*rng.uniform(.8,1.3),kb,kb*rng.uniform(.8,1.3)); c=tuple(lu(rng,800,1300) for _ in range(3))
    sand=radial.Medium(density_kg_per_m3=lu(rng,1300,2800),temperature_k=(300.,.5*(300+pour),pour),specific_heat_j_per_kg_k=c,conductivity_w_per_m_k=k)
    return metal,sand,(lu(rng,300,5000) if rng.random()<.75 else math.inf),pour,max(k)/min(c)/sand.density_kg_per_m3
def sizes(rng,neck):
    I=lambda a,b,k:k*int(rng.integers(math.ceil(a/k),max(math.floor(b/k),math.ceil(a/k))+1))
    H=I(16,28,2); L,W=I(H,3*H,4),I(H,3*H,4); l,w=I(.6*H,min(L,1.6*H),4),I(.6*H,min(W,1.6*H),4); h=I(.7*H,2*H,2)
    nl,nw,nh=(I(.5*l,l,4),I(.5*w,w,4),I(4,.4*H,2)) if neck else (l,w,0)
    return dict(casting=(L,W,H),neck=(nl,nw,nh),riser=(l,w,h))
def paint(q,axes):   # axes: centers in u; x=y=0 is the middle, z=0 the bottom of the casting. A center on a face counts as the program does: lower face inside, upper outside
    x,y,z=axes[0][:,None,None],axes[1][None,:,None],axes[2][None,None,:]; a=np.full(tuple(len(v) for v in axes),2,np.uint8); e=1e-7; b=0
    for name,m in (("casting",1),("neck",3),("riser",3)):
        l,w,h=q[name]; a[(x>=-l/2-e)&(x<l/2-e)&(y>=-w/2-e)&(y<w/2-e)&(z>=b-e)&(z<b+h-e)]=m; b+=h
    return a
def run(a,sp_m,mat):
    metal,sand,h,pour,_=mat; st.POUR_K=pour
    t=st.simulate_solidification(MaterialDomain(a,(0.,0.,0.),tuple(sp_m),T_,DEFAULT_ALIGNMENT),st.solver_materials(metal,sand,h),initial=st.InstantFill(pour_temperature_k=pour,mold_temperature_k=300.),settings=st.RunSettings(1e7,stop_when_solid=True),update_step=NativeUpdateStep,outer=st.OuterConditions({s:st.Adiabatic() for s in Side})).solidification_time_s
    return [float(t[a==1].max()),float(t[a==3].max())]
top=lambda q:sum(q[k][2] for k in q)
def grid(q,sp,off,sand_u):   # sp, off in u
    ax=[]
    for a in range(3):
        half=max(q[k][a] for k in q)/2; lo,hi=(-half,half) if a<2 else (0,top(q))
        i=math.floor((lo-off[a])/sp[a]+1e-9)-math.ceil(sand_u/sp[a]-1e-9); j=math.ceil((hi-off[a])/sp[a]-1e-9)+math.ceil(sand_u/sp[a]-1e-9); ax.append(off[a]+(np.arange(i,j)+.5)*sp[a])
    return ax
def reference(q,u,mat,sand_u,f):
    n=[round(max(q[k][a] for k in q)/2/f)+math.ceil(sand_u/f) for a in (0,1)]; m=math.ceil(sand_u/f)
    a=paint(q,[(np.arange(n[0])+.5)*f,(np.arange(n[1])+.5)*f,(np.arange(-m,round(top(q)/f)+m)+.5)*f]); return run(a,(f*u,)*3,mat)
def auto(q,u):
    L,W,H=[v*u for v in q["casting"]]; b=T0.boxes_union_mesh([((-L/2,-W/2,0.),(L/2,W/2,H))]); g=generate_voxel_grid(SurfaceMesh.from_arrays(b.vertices,b.faces,merge_vertices=False)).grid
    return [s/u for s in g.spacing_m],[-L/2/u,-W/2/u,0.]
mar=lambda t:100*(t[1]-t[0])/max(t)
def one(q,u,mat,sp,off,sand_u,**more):
    a=paint(q,grid(q,sp,off,sand_u)); n=[int((a==k).sum()) for k in (1,3)]; v=[math.prod(q["casting"]),math.prod(q["neck"])+math.prod(q["riser"])]
    small=min(q[k][i]/sp[i] for k in q for i in range(3) if q[k][2]); c=math.prod(sp)
    return dict(more,sp=sp,off=off,cells=n,volume_u3=v,smallest_voxels=small,volume_error=[100*(m*c/w-1) for m,w in zip(n,v)],t=run(a,[s*u for s in sp],mat) if min(n) else None)
if __name__=="__main__":
    which,part,parts=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]); f_=f"blocks_{which}.jsonl"
    done={json.loads(l)["i"] for l in open(f_)} if os.path.exists(f_) else set()
    for i in range(DRAWS[which]):
        if i%parts!=part or i in done: continue
        if os.path.exists(f_) and sum('"runs"' in l for l in open(f_))>=WANTED[which]+parts: break   # a few more than wanted, so that the first ones in order are complete
        rng=np.random.default_rng([SEED[which],i]); neck=i%2==1; mat=materials(rng); u=lu(rng,5e-4,2.5e-3); q=sizes(rng,neck); t0=time.time(); rec=dict(i=i,q=q,u=u,h=mat[2],pour=mat[3])
        sp,off=auto(q,u); dz=min(sp); sand=6*dz
        while True:
            a=one(q,u,mat,sp,off,sand,kind="auto"); need=3.5*math.sqrt(mat[4]*max(a["t"]))/u+dz
            if sand>=need or need>MAX_SAND*dz: break
            sand=math.ceil(need/dz)*dz
        if need>MAX_SAND*dz: rec["skipped"]="sand"
        elif abs(mar(a["t"]))>FAR+20: rec["skipped"]="far from equal on the automatic grid"
        else:
            rec["ref"]=reference(q,u,mat,sand,REF)
            if abs(mar(rec["ref"]))>FAR: rec["skipped"]="far"
            else:
                thin=min(q["casting"]+q["riser"]); rec["runs"]=[a]
                for k in (2,3,4,5,6):
                    for _ in range(2): e=thin/k; rec["runs"].append(one(q,u,mat,[e]*3,[float(v)*e for v in rng.uniform(0,1,3)],sand,kind="given",k=k))
                if which=="try": rec["ref1"]=reference(q,u,mat,sand,1)
        rec["sand_u"]=sand; rec["sec"]=round(time.time()-t0,1); open(f_,"a").write(json.dumps(rec)+"\n")
        print(i,rec.get("skipped") or f"ref {mar(rec['ref']):.1f} "+(f"ref1 {mar(rec['ref1']):.1f} " if "ref1" in rec else "")+" ".join("-" if r["t"] is None else f"{mar(r['t']):.0f}" for r in rec["runs"]),rec["sec"],flush=True)
