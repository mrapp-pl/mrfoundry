import sys; sys.path.insert(0,'WORKTREES/wt17/packages/mrf-mesh/tests')
import test_narrow_places as T
for sp in (0.,.002,.005):
    b=m=0;w=[];gap=[]
    for s in range(431):
        mesh,t=T.two_voids_in_a_block(s); ps=[p.thickness_m for p in (T.place_in(mesh,.012),T.low_place_in(T.surface(mesh),.012,(sp,)*3)) if p]
        if t<.012:
            b+=1
            if not ps: m+=1; gap.append(1-t/.012)
        if ps: w.append(min(ps)/t-1)
    print(sp,'below',b,'missed',m,'max gap',max(gap),'range',min(w),max(w))
