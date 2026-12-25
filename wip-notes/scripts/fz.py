# random skeletons: blocks joined by bars, some bars with a neck; compare poses
from h import *
import json
def casting(rng):
    kind=rng.choice(['chain','L','T','ring','comb'])
    L=[rng.uniform(70,110) for _ in range(4)]
    P={'chain':[(0,0),(1,0),(2,0)],'L':[(0,0),(1,0),(1,1)],'T':[(0,0),(1,0),(2,0),(1,1)],'ring':[(0,0),(1,0),(1,1),(0,1)],'comb':[(0,0),(1,0),(2,0),(0,1),(2,1)]}[kind]
    E={'chain':[(0,1),(1,2)],'L':[(0,1),(1,2)],'T':[(0,1),(1,2),(1,3)],'ring':[(0,1),(1,2),(2,3),(3,0)],'comb':[(0,1),(1,2),(0,3),(2,4)]}[kind]
    xs=[0,L[0],L[0]+L[1]]; ys=[0,L[2]]
    s=[rng.uniform(17,24) for _ in P]
    C=[(xs[a],ys[b]) for a,b in P]
    # T: sometimes the junction holds no block
    nob = kind=='T' and rng.random()<.5
    B=[];N=[]
    for i,(q,h) in enumerate(zip(C,s)):
        if nob and i==1: continue
        B.append(((q[0]-h,q[1]-h,-h),(q[0]+h,q[1]+h,h)))
    for a,b in E:
        if C[a]>C[b]: a,b=b,a
        ax=0 if abs(C[a][0]-C[b][0])>1 else 1
        r=rng.uniform(5,12); lo,hi=C[a][ax],C[b][ax]; o=C[a][1-ax]
        def seg(u,v,r,ra=None):
            q0=[0,0,-r];q1=[0,0,r];q0[ax]=u;q1[ax]=v;q0[1-ax]=o-r;q1[1-ax]=o+r
            B.append((tuple(q0),tuple(q1)))
        if rng.random()<.6 and not nob:
            u=lo+s[a]+rng.uniform(4,10); v=u+rng.uniform(2.5,8)
            if v<hi-s[b]-15:
                d=rng.choice([.21,.25,.4,1.0]); 
                seg(lo,u,r);seg(v,hi,r);seg(u-.5,v+.5,r-d); N.append((ax,o,u,v,round(d,2),round(r,2),a,b)); continue
        seg(lo,hi,r)
    return kind+('*' if nob else ''),B,N,C,s
if __name__=='__main__':
    s0,s1=int(sys.argv[1]),int(sys.argv[2]); P=[(0,0,0),(1,2,1),(7,11,15),(25,-40,33)]
    for seed in range(s0,s1):
        rng=np.random.default_rng(seed); kind,B,N,C,s=casting(rng)
        try: sol=bx(*B)
        except ValueError as e: print(seed,'skip',e); continue
        rs=[run(sol,p) for p in P]; ref=rs[0]['pk']; A=[];cr=[]
        for p,r in zip(P,rs):
            d=np.linalg.norm(ref[:,None]-r['pk'][None],axis=2); j=d.argmin(1)
            if len(r['pk'])==len(ref) and len(set(j))==len(ref) and d.min(1).max()<15: A.append((r['V'][j],r['M'][j]))
            # crossing: metal beyond neck (outside +1 diagonal) in the bar, held by the zone with the block on the other side
            blk=[]
            for q in C:
                dd=np.linalg.norm(r['pk']-np.array([*q,0]),axis=1); blk.append(int(dd.argmin())+1 if dd.min()<12 else None)
            g=3.47
            for ax,o,u,v,dl,rr,a,b in N:
                if blk[a] is None or blk[b] is None: continue
                w=r['own']; tr=np.abs(w[:,1-ax]-o)<rr
                end=C[b][ax]-s[b]
                m=tr&(np.abs(w[:,2])<rr)&(w[:,ax]>v+g)&(w[:,ax]<end); 
                f=(r['z'][m]==blk[a]).mean() if m.any() else 0
                m2=tr&(np.abs(w[:,2])<rr)&(w[:,ax]<u-g)&(w[:,ax]>C[a][ax]+s[a]); f2=(r['z'][m2]==blk[b]).mean() if m2.any() else 0
                if f>0 or f2>0: cr.append((p,f'd={dl} r={rr} len={v-u:.1f}',round(float(f),2),round(float(f2),2)))
        if len(A)>1:
            V,M=(np.array([x[k] for x in A]) for k in (0,1)); sv=(100*(V.max(0)/V.min(0)-1)).max(); sm=(100*(M.max(0)/M.min(0)-1)).max()
        else: sv=sm=-1
        print(seed,kind,'n',[len(r['pk']) for r in rs],f'match {len(A)} dV {sv:.1f} dM {sm:.1f}','CROSS' if cr else '',cr,flush=True)
