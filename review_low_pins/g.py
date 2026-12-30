import re,sys
src=open('f.py').read().split("c=collections.Counter()")[0].replace("int(sys.argv[1])","5").replace("int(sys.argv[2])","0"); exec(src)
import collections
for n in (12,16,24,32,48,64,96):
  for sub in (0,1,2):
    r=[]
    for rat in (.55,.6,.65,.7,.8,.9,1.0,1.2):
      k=0
      for s in range(12):
        m=pinblock('gon',8.,8.,8*rat,0,n)
        for _ in range(sub): m=m.subdivide()
        q=R.random(random_state=s).as_matrix(); M=SurfaceMesh.from_arrays(m.vertices@q.T,m.faces); inn=normals(M)
        k+=bool(narrowest_low_place(M,.030,inn,(.002,)*3) or narrowest_place(M,.030,inn))
      r.append(k)
    print('round n%d sub%d found of 12 at h/w .55 .6 .65 .7 .8 .9 1 1.2:'%(n,sub),r)
