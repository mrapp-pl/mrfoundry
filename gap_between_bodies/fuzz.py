from lib import *
import random
G.BODY_GAP_SEARCH_CELLS=30_000
t0=time.time(); seed=int(sys.argv[1]); bad=0; n=0; st={}
for i in range(seed,seed+400):
    if time.time()-t0>float(sys.argv[2]): break
    r=random.Random(i); U=r.uniform
    gap=r.choice([.05,.1,.2,.4,.8])
    kind=r.choice(['stack','stack','side','sleeve','cavity','many'])
    rot=r.choice([None,(U(0,90),U(0,90),U(0,90))])
    if kind=='stack':
        z=0;ms=[];ws=[]
        for k in range(r.choice([2,2,3])):
            X,Y,T=U(20,100),U(20,100),r.choice([U(4,12),U(15,50)]); x,y=U(0,20),U(0,20)
            ms.append(B((x,y,z),(x+X,y+Y,z+T))); z+=T+gap; ws.append(min(X,Y,T))
    elif kind=='side':
        a,b,c=U(5,60),U(30,100),U(10,60); d,e,f=U(4,60),U(20,80),U(10,80)
        ms=[B((0,0,0),(a,b,c)),B((a+gap,5,0),(a+gap+d,5+e,f))]; ws=[min(a,b,c),min(d,e,f)]
    elif kind=='sleeve':
        ri=U(8,30);t=U(3,10);T=U(12,40);h=U(20,80)
        ms=[ann(ri,ri+t,0,h,48),ann(ri+t+gap,ri+t+gap+T,0,h,48)]; ws=[t,T,h]
    elif kind=='cavity':
        s=U(8,30);w=U(5,30);inn=B((-s-gap,)*3,(s+gap,)*3); inn.invert()
        ms=[B((-s-gap-w,)*3,(s+gap+U(5,40),)*3),inn,B((-s,)*3,(s,)*3)]; ws=[2*s,min(-ms[0].bounds[0][0]-s-gap,ms[0].bounds[1][0]-s-gap)]
    else:
        T=U(15,40);p=U(4,15);ms=[B((0,0,0),(120,120,T))]; ws=[T,p]
        for a in range(3):
            for b in range(3): ms.append(B((10+36*a,10+36*b,T+gap),(38+36*a,38+36*b,T+gap+p)))
    true=min(ws)
    ref=r.choice([None,30_000,100_000]); mv=r.choice([None,None,3,8]); 
    kw=dict(max_cells=r.choice([400_000,1_000_000]))
    if ref: kw['refine_to_cells']=ref
    if mv: kw['min_voxels_across_wall']=mv
    try: g=generate_voxel_grid(sm(*ms,rot=rot),**kw)
    except Exception as e: print(i,kind,'EXC',type(e).__name__,str(e)[:150],flush=True); continue
    n+=1; w=g.thinnest_wall_m; q={x.quantity for x in g.warnings}
    serious=q-{'near_body_pairs'}
    s='none' if w is None else ('right' if abs(w*1e3-true)<=max((g.thinnest_wall_uncertainty_m or 0)*1e3,2e3*g.grid.max_spacing_m)*1.05 else 'WRONG')
    print("CASE",i,kind,s,w and round(w*1e3,2),"true=%.2f"%true,"W" if serious else "-",sorted(serious),flush=True)
    k=(s,'warned' if serious else 'silent'); st[k]=st.get(k,0)+1
    if s=='WRONG' and not serious or (s=='none' and 'spacing_m' not in q):
        print(i,kind,s,'true=%.2f wall=%s u=%s h=%.2f'%(true,w and round(w*1e3,2),g.thinnest_wall_uncertainty_m,g.grid.max_spacing_m*1e3),[round(a,2) for a in ws],'gap',gap,'rot',rot,kw,sorted(q),flush=True)
print(n,st)
