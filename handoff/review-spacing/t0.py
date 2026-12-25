from lib import *
import mrfoundry.native,mrfoundry.geometry
print(VER,G.__file__,mrfoundry.native.__file__,mrfoundry.geometry.__file__)
g,t=gen(mesh([ring(20,50,50),cyl(20,100,(0,0,25),turn=7)]),1_000_000); print(summ(g,t))
a,d=analyze(mesh([ring(20,50,50),cyl(20,100,(0,0,25),turn=7)]),1_000_000); print(d,type(a),[x for x in dir(a) if x[0]!='_'])
