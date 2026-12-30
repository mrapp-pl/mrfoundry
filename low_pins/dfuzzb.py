import pickle
from h import *
from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
def make(i):
    r=np.random.default_rng(5000+i); s=box((-50,-50,0),(50,50,r.choice([25,35,50])));
    H=0
    import OCP
    Z=float(r.choice([25,35,50])); s=box((-50,-50,0),(50,50,Z)); info=[f'Z{Z}']
    spots=[(-28,-28),(28,-28),(-28,28),(28,28)]; r.shuffle(spots)
    h=float(r.choice([5,6,8,10])); 
    k=r.integers(1,4)
    # one low pin in the height window (h/4 .. h/2)
    ph=r.uniform(.27,.49)*h; w=ph/r.uniform(.55,.95); x,y=spots[0]
    s=fuse(s,box((x-w/2,y-w/2,Z),(x+w/2,y+w/2,Z+ph))); info.append(f'pin w{w:.2f} h{ph:.2f}')
    for j in range(1,k+1):
        x,y=spots[j]; t=r.integers(0,5)
        if t==0: d=r.uniform(.1,.6)*Z; R=r.uniform(4,10); s=cut(s,fuse(cone((x,y,d+.6*R),R,R,100),cone((x,y,d),.001,R,.6*R))); info.append(f'drill left{d:.2f}')
        if t==1: d=r.uniform(1,2.4)*h; sg=np.sign(y); s=cut(s,box((x-10,min(sg*(50-d),sg*(50-d-8)),3+.3*Z),(x+10,max(sg*(50-d),sg*(50-d-8)),200))); info.append(f'slot wall{d:.2f}')
        if t==2: w=r.uniform(.8,2.4)*h; q=r.uniform(.5,1.5)*w; s=fuse(s,box((x-w/2,y-w/2,Z),(x+w/2,y+w/2,Z+q))); info.append(f'pin2 w{w:.2f} h{q:.2f}')
        if t==3: w=r.uniform(1,3)*h; s=fuse(s,box((x-w/2,y-14,Z),(x+w/2,y+14,Z+8)),box((x-14,y-14,Z+8),(x+14,y+14,Z+36))); info.append(f'web w{w:.2f}')
        if t==4: w=r.uniform(8,22); s=fuse(s,cone((x,y,Z),w,w,r.uniform(10,50))); info.append(f'boss{w:.1f}')
    return mesh(s),h,info
if __name__=='__main__':
    n=int(sys.argv[1]); out={}
    for i in range(n):
        try: m,h,info=make(i)
        except Exception as e: out[i]=('shape',repr(e)[:80]); continue
        r=hot_spot_convergence(m,h/1000); f=lambda ws:[(w.quantity,w.value) for w in ws]
        c,q=r.grid_warnings
        out[i]=(h,info,r.comparison.agrees,r.is_confirmed,f(c),f(q),f(r.doubtful_warnings),tuple(r.study.fine.grid.spacing_m))
        pickle.dump(out,open(f"dfuzzb_{'new' if NEW else 'old'}.pkl",'wb'))
