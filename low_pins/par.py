import sys,pickle; name,p,n=sys.argv[1],*map(int,sys.argv[2].split('/')); N=int(sys.argv[3])
M=__import__(name); f=lambda ws:[(w.quantity,w.value) for w in ws]; out={}
for i in range(p,N,n):
    try: m,h,info=M.make(i)
    except Exception as e: out[i]=('shape',repr(e)[:80]); continue
    r=M.hot_spot_convergence(m,h/1000); c,q=r.grid_warnings; out[i]=(h,info,r.comparison.agrees,r.is_confirmed,f(c),f(q),f(r.doubtful_warnings),tuple(r.study.fine.grid.spacing_m))
pickle.dump(out,open(f'{name}_new_{p}.pkl','wb'))
