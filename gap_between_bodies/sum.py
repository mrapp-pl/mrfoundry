import json,re
def load(f): return {(r['s'],r['g'],r['p']):r for r in map(json.loads,open(f))}
N,O=load('new'),load('old'); T={'plate2':30,'step2':25,'block1':50,'side1':40,'tee1':20,'disk1':40,'thin2':8,'pad1':6}
def j(r):
    m=[m for q,m in r['w'] if q=='near_body_pairs']
    return re.search(r'\((\d) joined.*?(\d) kept',m[0]).groups() if m else None
def ok(r,t): return r['wall'] is not None and abs(r['wall']-t)<=(r['unc'] or .05*t)+.05
for n,D in(('new',N),('old',O)):
    G={k:r for k,r in D.items() if k[1]>0 and 'err' not in r}
    print(n,len(G),'err',sum('err' in r for r in D.values()),'wall ok',sum(ok(r,T[k[0]]) for k,r in G.items()),'none',sum(r['wall'] is None for r in G.values()),'at limit',sum(any(q=='spacing_m' for q,_ in r['w']) for r in G.values()),'time',round(sum(r['t'] for r in G.values())),'no near warn',[k for k,r in G.items() if j(r) is None],'mixed',sum(j(r)==('1','1') for r in G.values() if j(r)))
    print('   wall bad:',[(k,r['wall'] and round(r['wall'],1),r['unc'],[q[:12] for q,_ in r['w']]) for k,r in G.items() if not ok(r,T[k[0]])])
c=[k for k in O if k in N and k[1]>0 and 'err' not in O[k]]
print('both',len(c),'same grid',sum(abs(N[k]['h']-O[k]['h'])<1e-9 for k in c),'time',round(sum(N[k]['t'] for k in c)),round(sum(O[k]['t'] for k in c)),'max dmod',max(abs(N[k]['mod']-O[k]['mod']) for k in c))
for k in c:
    if abs(N[k]['h']-O[k]['h'])>1e-9: print(k,'|'.join('h%.2f M%.1f wall %s j%s spots %s t%.0f'%(r['h'],r['M'],r['wall'] and round(r['wall'],1),j(r),['%.1f'%z['r'] for z in r['z']],r['t']) for r in(O[k],N[k])))
