from sh import *
from mrfoundry.mesh.narrow_places import narrowest_low_place,narrowest_place
src=open('f.py').read(); exec(src[src.index('def normals'):src.index('def pinblock')]); exec(src[src.index('def pinblock'):src.index('def ball')])
class Z:
    def uniform(s,a,b,n=None): return 0. if n is None else np.zeros(n)
rng=Z()
def split(m,f,z=.05):
    V=list(map(tuple,m.vertices)); F=[tuple(t) for t in m.faces]; E={}
    foot=lambda a,b: abs(V[a][2]-z)<1e-9 and abs(V[b][2]-z)<1e-9 and max(np.hypot(*V[a][:2]),np.hypot(*V[b][:2]))<.03
    sides=[t for t in F if any(V[i][2]>z+1e-6 for i in t)]
    for t in sides:
        for k in range(3):
            a,b=t[k],t[(k+1)%3]
            if foot(a,b): E[frozenset((a,b))]=len(V); V.append(tuple(np.array(V[a])*(1-f)+np.array(V[b])*f))
    G=[]
    for t in F:
        k=[i for i in range(3) if frozenset((t[i],t[(i+1)%3])) in E]
        if not k: G.append(t); continue
        assert len(k)==1; i=k[0]; a,b,c=t[i],t[(i+1)%3],t[(i+2)%3]; v=E[frozenset((a,b))]; G+=[(a,v,c),(v,b,c)]
    m=trimesh.Trimesh(np.array(V),G,process=False); assert m.is_watertight; return m
for f in (None,.5,.4,.3,.2):
  r=[]
  for rat in (.55,.6,.7,.8,.9,1.1):
    m=pinblock('box',10.,10.,10*rat,0,4); m=split(m,f) if f else m
    M=S(m); q=narrowest_place(M,.0299,normals(M)); p=narrowest_low_place(M,.03,normals(M),(.002,)*3); r.append(('low' if p else '-')+'/'+('first' if q else '-'))
    if rat==.7: show('  automatic, split %s'%f,M)
  print('square pin 10, foot edges split at',f,'h/w .55 .6 .7 .8 .9 1.1:',r)
