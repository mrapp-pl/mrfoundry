# three cubes in a row; bar 1 (r=10) has a neck next to cube 1, bar 2 even with r=r2
from h import *
P=[(0,0,0),(1,2,3),(7,11,15),(25,-40,33)]
for rn,r2 in ((9.8,9.87),(9.7,9.85),(9.65,9.83),(9.6,9.8),(9.7,None),(9.7,9.5),(9.7,12)):
    b=[((-20,-20,-20),(20,20,20)),((19,-rn,-rn),(26,rn,rn)),((25,-10,-10),(110,10,10)),((109,-22,-22),(153,22,22))]
    if r2: b+=[((152,-r2,-r2),(220,r2,r2)),((219,-24,-24),(267,24,24))]
    out=[];V=[];M=[]
    for p in P:
        r=run(bx(*b),p); o,z=r['own'],r['z']; far=(o[:,0]>26+3.47)&(o[:,0]<109)
        one=int(np.argmin(r['pk'][:,0])); out.append(round(100*float((z[far]==one+1).mean())))
        s=np.argsort(r['pk'][:,0]); V.append(r['V'][s]); M.append(r['M'][s])
    V,M=np.array(V),np.array(M)
    print(f'neck {rn} bar2 {r2}: % of bar behind neck lost to cube 1:',out,'V',np.round(V[3],1),'M',np.round(M[3],2),flush=True)
