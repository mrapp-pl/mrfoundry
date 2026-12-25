import sys,io,contextlib; sys.path.insert(0,'.')
with contextlib.redirect_stdout(io.StringIO()):
    from evaluate import *
m=lambda t:100*(t[1]-t[0])/max(t[:2])
rng=np.random.default_rng(1)
def bo(rs,A,B):
    ea=np.array([[abs(m(x)-m(r['b'])) for x in r[A]] for r in rs]); eb=np.array([[abs(m(x)-m(r['b'])) for x in r[B]] for r in rs])
    d=[]
    for _ in range(4000):
        k=rng.integers(0,len(rs),len(rs)); d.append(np.median(ea[k])-np.median(eb[k]))
    ca,cb=ea.mean(1),eb.mean(1)
    print(f"   {A}-{B}: med {np.median(ea):.2f} vs {np.median(eb):.2f}, diff CI {np.percentile(d,[2.5,97.5]).round(2)}, {B} better in {int((cb<ca).sum())}/{len(rs)} cases; p90 {np.percentile(ea,90):.1f}/{np.percentile(eb,90):.1f} max {ea.max():.1f}/{eb.max():.1f}")
d3=join(load("fresh_3d_*.jsonl"),all_("extra_3d.jsonl")); d13=[r for r in d3 if 'v4' in r]
print("missing v4:",[r['i'] for r in d3 if 'v4' not in r])
for nm,rs,ks in (("old",old,("v2","v3","v3r","v4")),("fresh",fb,("v3","v3r","v4")),("3D-13",d13,("v2","v3","v3r","v4"))):
    print(nm,len(rs))
    for k in ks: bo(rs,"s",k)
    bo(rs,"v3","v4")
    t=np.array([m(r['b']) for r in rs]); print("   true margins: <-1:",(t<-1).sum(),"-10..-1:",((t<-1)&(t>-10)).sum(),"-5..-1:",((t<-1)&(t>-5)).sum(),"-1..0",((t<0)&(t>=-1)).sum(),"0..1",((t>=0)&(t<=1)).sum(),">1",(t>1).sum())
    for k in ("s",)+ks:
        a=sum(any(m(x)>0 for x in r[k]) for r in rs if m(r['b'])<-1); b=sum(any(m(x)<0 for x in r[k]) for r in rs if m(r['b'])>1); n=sum(sum(m(x)<0 for x in r[k]) for r in rs if m(r['b'])>1)
        print(f"   {k}: false later cases {a}; false EARLIER cases (true>1) {b} runs {n}")
sk=[r for f in glob.glob('fresh_blocks_*.jsonl') for r in map(json.loads,open(f)) if 'skipped' in r]; ids_={r['i'] for r in sk}
print("skipped 2D",len(sk),sorted(r['skipped'] for r in sk))
C=dict(draw(SEED,NB*3))
def feat(c):
    g=[x/4 for x in c['g']]; M,S=c['metal'],c['sand']; return [2*g[0],g[1],2*g[4],g[5],c['dx']*1e3,min(c['h'],1e5),(max(S.conductivity_w_per_m_k)/min(S.specific_heat_j_per_kg_k)/S.density_kg_per_m3)*1e7,M.density_kg_per_m3*M.latent_heat_j_per_kg/1e9]
for nm,sel in (("used",[c for i,c in C.items() if i not in ids_]),("skipped",[C[i] for i in ids_])): print(nm,len(sel),"median cw,ch,rw,rh,dx mm,h,a sand,rhoL",np.median([feat(c) for c in sel],0).round(2))
print("3D recs",[(r['i'],r.get('skipped')) for f in sorted(glob.glob('fresh_3d_*.jsonl')) for r in map(json.loads,open(f))])
for r in d3: print(r['i'],[q/4 for q in r['g']],"true %.1f"%m(r['b']),{k:[round(m(x),1) for x in r[k]] for k in ("s","v2","v3","v3r","v4") if k in r})
print("mean unique offsets",np.mean([len({tuple(x) for x in r['s']}) for r in fb]))
for nm,rs in(("old",old),("fresh",fb)):
    print("largest v4 err",nm)
    for r in sorted(rs,key=lambda r:-max(abs(m(x)-m(r['b'])) for x in r['v4']))[:4]: print(r['i'],r.get('g'),"true %.1f"%m(r['b']),{k:[round(m(x),1) for x in r[k]] for k in('s','v3','v4')})
    print("largest s-v4 difference")
    for r in sorted(rs,key=lambda r:-max(abs(m(x)-m(y)) for x,y in zip(r['s'],r['v4'])))[:5]: print(r['i'],r.get('g'),"true %.1f"%m(r['b']),r['b'],{k:[round(m(x),1) for x in r[k]] for k in('s','v3','v4')})
for a,b in (("ts","tv3"),("ts","tv3r")): bo(fb,a,b)
e=lambda k:np.array([[m(x)-m(r['b']) for x in r[k]] for r in fb])
print("turned |margin change ts->tv3| median",np.median(abs(e('tv3')-e('ts'))), "p90",np.percentile(abs(e('tv3')-e('ts')),90),"max",abs(e('tv3')-e('ts')).max())
for lo,hi in((0,2),(2,3),(3,4),(3,9),(4.5,9)):
    q=[r for r in ro if lo<=r['R']<hi]; print("round",lo,hi,len(q),{k:np.median([abs(100*(x/r['b']-1)) for r in q for x in r[k]]).round(2) for k in('s','v2','v3','v3r')},"v3r better cases",sum(np.mean([abs(x/r['b']-1) for x in r['v3r']])<np.mean([abs(x/r['b']-1) for x in r['s']]) for r in q))
q=[r for r in ro if r['R']>=3]; ea,eb=[np.array([[abs(100*(x/r['b']-1)) for x in r[k]] for r in q]) for k in('s','v3r')]; d=[]
for _ in range(4000): k=rng.integers(0,len(q),len(q)); d.append(np.median(ea[k])-np.median(eb[k]))
print("round R>=3 s-v3r CI",np.percentile(d,[2.5,97.5]),"p90",np.percentile(ea,90),np.percentile(eb,90))
