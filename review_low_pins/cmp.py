import json,glob,collections
L=lambda t:{(r['name'],r['pose']):r for f in glob.glob(t+'.[0-2]') for r in map(json.loads,open(f))}
a,b=L('r18m'),L('r18'); print(len(a),len(b),set(a)^set(b))
def ok(r): return r['hand'] is not None and abs(r['wall']-r['hand'])<=((r['unc'] or 0.) + (.001 if r['unc'] else .001*r['h']) )+1e-9
for n,d in(('before',a),('after',b)):
    h=[r for r in d.values() if r.get('hand') is not None and r.get('wall') is not None]
    print(n,'hand',len(h),'right',sum(map(ok,h)),'silent wrong',sum(not ok(r) and not r['warnings'] for r in h),'right with warnings',sum(ok(r) and bool(r['warnings']) for r in h),'warned',sum(bool(r['warnings']) for r in d.values()),'time',round(sum(r['s'] for r in d.values()),1),'max gb',max(r['gb'] for r in d.values()))
for k in a:
    x,y=a[k],b[k]
    if any(x.get(q)!=y.get(q) for q in('wall','h','cells')): print('GRID/WALL',k)
    if x['warnings']!=y['warnings'] or x.get('unc')!=y.get('unc'): print(k,'hand',x['hand'],'wall %.3g'%x['wall'],'unc',x['unc'],'->',y['unc'],[w[:12] for w in x['warnings']],'->',[w[:12] for w in y['warnings']])
