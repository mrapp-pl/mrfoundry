from fresh import *
import time
def tab(name,jobs):
    r=go(jobs); d={}
    for q in r: d.setdefault(tuple(q[0]),[]).append(q)
    print(name)
    for k,q in d.items():
        n=sorted({len(a[3]) for a in q}); b=[a[6] for a in q if len(a[3])==2]; h=k[3]
        print('  a %g d %.3f L %g h %g | d/diag %.3f voxels across %.1f | zones %s cross %d/%d max %.0f%%'%(*k,k[1]/(h*3**.5),k[0]/h,n,sum(x>1 for x in b),len(b),max(b) if b else -1),flush=True)
    json.dump(r,open('b_%s.json'%name,'w'))
J=lambda a,d,L,h:[((a,d,L,h),bar(a,d,L),h,p) for p in range(6)]
t=time.time()
if 'd' in sys.argv[1]: tab('d',[j for a in(12,20,30) for d in(.05,.1,.15,.2,.25,.3,.35) for j in J(a,d,6,2)])
if 'L' in sys.argv[1]: tab('L',[j for L in(1,2,3,12) for d in(.15,.2,.25,.3,.35,.5) for j in J(20,d,L,2)])
if 'h' in sys.argv[1]: tab('h',[j for h in(1.5,3,4) for r in(.03,.045,.06,.075,.09,.12) for j in J(20,r*h*3**.5,3*h,h)])
if 'v' in sys.argv[1]: tab('v',[j for n in(3,4,5,6) for r in(.045,.06,.075,.09,.12) for j in J(2*n,r*2*3**.5,6,2)])
print(round(time.time()-t))
