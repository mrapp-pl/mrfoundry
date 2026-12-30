import json; from collections import defaultdict
X='PINS_DIR/'
for st in ('ordinary','ordrot','c480'):
    A,B=({r['i']:r for r in map(json.loads,open(f'{X}real_{st}_{w}.jsonl'))} for w in (15,17)); T=defaultdict(lambda:defaultdict(int)); assert A.keys()==B.keys()
    for i,a in A.items():
        b=B[i]; t=T[a['group']]; t['n']+=1
        if 'error' in a or 'error' in b: t['err']+=1; t['err_differs']+=a.get('error')!=b.get('error'); continue
        t['grid_differs']+=a['grid']!=b['grid']; na,nb=([w for w in r['w'] if 'narrow' in w[0]] for r in (a,b)); t['old']+=bool(na); t['new']+=bool(nb); t['added']+=bool(nb) and not na; t['lost']+=bool(na) and not nb; t['changed']+=bool(na) and bool(nb) and na!=nb
        t['other_warnings_differ']+=[w for w in a['w'] if 'narrow' not in w[0]]!=[w for w in b['w'] if 'narrow' not in w[0]]
        if na!=nb: print('  ',st,a['name'],[1e3*w[1] for w in na],'->',[1e3*w[1] for w in nb],'h',1e3*max(b['grid'][0]),a['feat'])
    print(st); [print('    ',g,dict(t)) for g,t in T.items()]; print('  s',round(sum(r['s'] for r in A.values())),round(sum(r['s'] for r in B.values())))
