import json,sys,collections
sd=sys.argv[1]; o=json.load(open(f'rg_{sd}_old.json'));n=json.load(open(f'rg_{sd}_new.json')); c=collections.Counter(); to=tn=0
for a,b in zip(o,n):
    A,B=a['s'],b['s']
    if 'err' in A or 'err' in B: c['err']+=1; print(a['i'],A if 'err' in A else '',B if 'err' in B else ''); continue
    to+=A['t'];tn+=B['t']
    same=A['h']==B['h']; c[('oldgap',A['gap_ok'],'newgap',B['gap_ok'],'same' if same else 'diff')]+=1
    bad=(A['gap_ok'] and not B['gap_ok']) or (not B['gap_ok'] and 'unresolved_gap_fraction' not in B['w']) or (A['surf_ok'] and not B['surf_ok']) or (A['gap_ok'] and not same)
    if bad or (B['gap']>A['gap']+.03): print('BAD' if bad else 'more',{k:a[k] for k in ('i','kind','mc','g','extra','rot','turned')},'\n   old',{k:A[k] for k in('h','gap','surf','est','n','w')},'\n   new',{k:B[k] for k in('h','gap','surf','est','n','w')})
print(c,'time',round(to),round(tn))
