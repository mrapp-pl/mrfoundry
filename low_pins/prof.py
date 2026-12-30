import sys,time,pickle,cProfile,pstats; X='PINS_DIR'; sys.path.insert(0,X)
import proto; from a import *
B=box((-150,-150,0),(150,150,30)); H=[cone((x,y,-1),3,3,40) for x in range(-90,91,20) for y in range(-130,131,40)]
m=mesh(cut(B,*H),defl=.002,ang=.03); pickle.dump((np.asarray(m.vertices_m),np.asarray(m.faces)),open(X+'/bores.pkl','wb'))
for k,f in (('old',proto.off),('new',proto.on)):
    f(); s=__import__('mrfoundry.mesh.narrow_places',fromlist=['x'])._starts(m,inw(m),.028); print(k,'starts',len(s.points))
    p=cProfile.Profile(); p.enable(); r=find(m,28); p.disable(); print(k,r); pstats.Stats(p).sort_stats('cumtime').print_stats(14)
