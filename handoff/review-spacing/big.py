from lib import *
import resource
def ico(r,x,s=7,rot=0):
    q=trimesh.creation.icosphere(subdivisions=s,radius=r*1e-3); 
    if rot: q.apply_transform(trimesh.transformations.rotation_matrix(np.radians(rot),[1,2,3]))
    q.apply_translation([x*1e-3,0,0]); return q
for name,p in (('open',[ico(20,0),ico(20,60),ico(20,120)]),('closed',[ico(20,0),ico(20,41e0-.98),ico(20,80.04)]),('cavity',None)):
    if p is None:
        c=ico(20.05,0); c.faces=c.faces[:,::-1]; p=[box((-45,-40,-35),(45,40,35)),c,ico(20,0,7,13),ico(20,80)]
    m=mesh(p,(17,31,43)); g,d=gen(m,int(sys.argv[1])); s=summ(g,d); import hashlib
    print(VER,name,len(m.faces),{k:s[k] for k in('h','cells','est','gap','n','t','w')},hashlib.md5(g.grid.mask.tobytes()).hexdigest()[:8],[round(q.spacing_m*1e3,2) for q in g.estimate_passes],'RSS MB',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024,flush=True)
