import json
o=json.load(open('rw_old.json'));n=json.load(open('rw_new.json'))
find=lambda s,w: s['est'] is not None and s['est']<1.35*w
WALL={'spacing_m','thinnest_wall_estimate_change_voxels','voxels_across_thinnest_wall'}
import collections;c=collections.Counter()
for a,b in zip(o,n):
    assert {k:v for k,v in a['n'].items() if k!='t'}=={k:v for k,v in b['n'].items() if k!='t'} , a
    w=a['w']; k=(find(a['n'],w),find(a['s'],w),find(b['s'],w)); c[k]+=1
    if k[1] and not k[2]: print(('LOST2' if k[0] else 'lost '),a['i'],a['kind'],'w',w,'hh',a['hh'],'L',a['L'],'rot',a['rot'],'| noslit h',a['n']['h'],a['n']['est'],a['n']['w'],'| old',a['s']['h'],a['s']['est'],'| new',b['s']['h'],b['s']['est'],'thin',b['s']['thin'],'surf',b['s']['surf'],b['s']['w'])
print('(noslit,old slit,new slit) finds:',c)
