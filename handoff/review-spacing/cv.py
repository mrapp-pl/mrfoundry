import json,sys
o=json.load(open('rw_old.json'));n=json.load(open('rw_new.json'))
f=lambda s,w: s['est'] is not None and s['est']<1.35*w
for t in ['old','new']+sys.argv[1:]:
    v=json.load(open(f'rw_{t}.json')); k=[(f(a['n'],a['w']),f(a['s'],a['w']),f(b['s'],a['w'])) for a,b in zip(o,v)]
    print(t,'found with slit',sum(x[2] for x in k),'| lost vs old',sum(x[1] and not x[2] for x in k),'| lost though no-slit finds it',sum(x[0] and not x[2] for x in k),'| cells',sum(b['s']['cells'] for b in v)/1e6,'t',round(sum(b['s']['t'] for b in v)), 'at limit',sum('spacing_m' in b['s']['w'] for b in v))
