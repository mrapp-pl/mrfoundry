from h import *
from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
def rep(m,sp,name=''):
    r=hot_spot_convergence(m,sp)
    c,f=r.grid_warnings
    s=lambda ws:[(w.quantity[:22],w.value and round(w.value*1000,2)) for w in ws]
    print('wt17' if NEW else 'wt15',name,'agrees',r.comparison.agrees,'CONFIRMED',r.is_confirmed,'est',[round(g.wall_estimate.thickness_m*1000,1) for g in (r.study.coarse,r.study.fine)],'\n   h',s(c),'\n   h/2',s(f),'\n   doubt',s(r.doubtful_warnings),flush=True)
    return r
if __name__=='__main__':
    B=box((-50,-50,0),(50,50,50))
    drill=cut(B,fuse(cone((20,20,13+4.8),8,8,60),cone((20,20,13),0.001,8,4.8)))
    pinB=box((-32.5,-32.5,50),(-27.5,-27.5,52.8))
    for n,s in (('drill tip only',drill),('drill tip + low pin',fuse(drill,pinB)),('low pin only',fuse(B,pinB))):
        rep(mesh(s),.006,n)
