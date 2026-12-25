from h import *
rng=np.random.default_rng(int(sys.argv[1])) if len(sys.argv)>1 else np.random.default_rng(0)
R1=Rotation.align_vectors([[1,1,1]],[[0,1,0]])[0].as_euler('xyz',degrees=True)
def neck(side,d,L,p,sh):
    H=side/2; e=[2.2*side,2.2*side+L,2.2*side+L+3*side,4.2*side+L+3*side]
    s=bx(*[((-k,a,-k),(k,b,k)) for a,b,k in ((0,e[0],1.1*side),(e[0]-1,e[1]+1,H-d),(e[1],e[2]+1,H),(e[2],e[3],side))])
    r=run(s,p,shift=sh); o,z,pk=r['own'],r['z'],r['pk']; dg=3.47; far=int(np.argmax(pk[:,1]))+1; near=int(np.argmin(pk[:,1]))+1
    return len(pk),(z[o[:,1]>e[1]+dg]!=far).mean(),(z[o[:,1]<e[0]-dg]!=near).mean()
for name,p in (('along (1,1,1)',tuple(R1)),('45 about x',(45.,0.,0.)),('45.5,1',(45.5,1,1))):
  for L,d in ((2,.2),(2,.3),(2,.5),(3,.2),(3,.3),(4,.2)):
    bad=[];n=10
    for t in range(n):
        side=float(rng.choice([8.5,12,16,20])); k,a,b=neck(side,d,L,p,rng.uniform(-1,1,3))
        if a or b: bad.append((side,round(float(max(a,b)),2)))
    print(name,'neck length',L,'step',d,'crossed',len(bad),'of',n,bad[:5],flush=True)
