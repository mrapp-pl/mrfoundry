"""Which warning would have named the runs with a wrong order, or a margin that is much too large? (today's method, 2D blocks)"""
from evaluate import *
mats={**{("old",i):c for i,c in materials()}}
rows=[]
def add(tag,r,c):
    g,ms=c["g"],r["ms"]
    for o in range(4):
        a=a4.ids(g,ms,1,o)[:,:,0]; tv,_=body(g,o,ms); va=100*((a==1).sum()/tv[1]-1); vr=100*((a==3).sum()/tv[3]-1)
        met=a!=2; col=met.sum(0); rowsn=np.flatnonzero(met.any(0)); casting=(a==1).any(0); ris=(a==3).any(0)
        nw=int(col[casting].max()); T=[100*(nw/(g[0]/4)-1),100*(casting.sum()/(g[1]/4)-1),100*(int(col[ris].max())/(max(g[4],g[2])/4)-1),100*(ris.sum()/((g[3]+g[5])/4)-1)]
        if g[2] and g[3]: T.append(100*(int(col[ris].min())/(min(g[2],g[4])/4)-1))
        rows.append((tag,r["i"],o,m(r["b"][:2]),m(r["s"][o][:2]),va,vr,*[max(T,key=abs)]))
src=load(str(D/"reg_off.jsonl"))
for i,c in materials(): 
    if i in src: add("old",src[i],c)
fbs=load("fresh_blocks_*.jsonl")
for i,c in draw(SEED,NB*3):
    if i in fbs: add("fresh",fbs[i],c)
A=np.array([r[3:] for r in rows]); true,run_,va,vr,th=A.T; wrong=(run_>0)&(true<-1); big=run_-true>5
print("\nruns",len(A),"wrong later, true<-1:",wrong.sum(),"| margin too large by >5 points:",big.sum())
for name,f in (("volume of a body >5%",np.maximum(abs(va),abs(vr))),("casting too small or riser too large >5%",np.maximum(-va,vr)),("difference riser-casting volume >5%",vr-va),("any wall >5%",abs(th))):
    for lim in (5,10): w=f>lim; print(f"  {name.replace('5%',str(lim)+'%'):45} warns in {100*w.mean():.0f} % of runs, finds {w[wrong].sum()} of {wrong.sum()} wrong, {w[big].sum()} of {big.sum()} too large")
print("corr of margin error with (riser-casting volume)",np.corrcoef(run_-true,vr-va)[0,1]); print("riser volume >5%% off: %.0f%%, casting %.0f%%"%(100*(abs(vr)>5).mean(),100*(abs(va)>5).mean()))
for r in rows:
    if r[4]>0 and r[3]<-1: print("   ",r[:3],[round(float(x),1) for x in r[3:]])
