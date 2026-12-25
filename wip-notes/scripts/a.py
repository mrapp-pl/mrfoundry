from fresh import *
hs=[float(q) for q in sys.argv[1].split(',')]; ks=list(N) if len(sys.argv)<3 else sys.argv[2].split(',')
r=go([(k,N[k],h,p) for k in ks for h in hs for p in range(6)]); json.dump(r,open('a_%s_%s.json'%(sys.argv[1],sys.prefix.split('/')[-2]),'w'))
for k in ks:
    X0=np.array(next(q for q in r if q[0]==k)[3])
    for h in hs:
        q=[a for a in r if a[0]==k and a[1]==h]; m=[match(X0,a) for a in q]; ok=[a for a in m if a]; b=[a[6] for a in q]
        V=np.array([a[0] for a in ok]);M=np.array([a[1] for a in ok])
        print(k,h,'zones',sorted({len(a[3]) for a in q}),'spread V %.1f M %.1f'%(100*(V.max(0)/V.min(0)-1).max(),100*(M.max(0)/M.min(0)-1).max()),'mean V',V.mean(0).round(1).tolist(),'M',M.mean(0).round(2).tolist(),'' if b[0] is None else 'cross %d/%d max %.1f%%'%(sum(x>1 for x in b),len(b),max(b)),flush=True)
