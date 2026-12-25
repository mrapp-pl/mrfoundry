import json,glob,sys
def recs():
    for l in open("docs/measurements/data/riser-margin-2026-12-24/reg_off.jsonl"):
        r=json.loads(l)
        if "s" in r: yield "old",r
        else: print("no s:",r["i"],list(r)[-3:])
    for f in glob.glob("work/fresh_blocks_*.jsonl"):
        for l in open(f):
            r=json.loads(l)
            if "s" in r: yield "fresh",r
mar=lambda c,k:100*(k-c)/(c if c>k else k)
tot={};wr=[];d_old=[];seen=set();dup=0;ties=[]
for tag,r in recs():
    if (tag,r["i"]) in seen: dup+=1; continue
    seen.add((tag,r["i"])); t=mar(r["b"][0],r["b"][1]); cw,ch,nw,nh,rw,rh=r["g"]; vc=cw*ch/16; vr=(nw*nh+rw*rh)/16
    for o,s in enumerate(r["s"]):
        tot[tag]=tot.get(tag,0)+1; q=mar(s[0],s[1]); d=None
        if tag=="old": d=100*(s[3]/vr-s[2]/vc); d_old.append(d)   # cell counts of the raw file
        if t<-1 and q>0: wr.append((tag,r["i"],o,round(t,2),round(q,2),None if d is None else round(d,1)))
print(tot,"dup",dup,"wrong runs",len(wr),"cases",len({w[:2] for w in wr}))
for w in wr: print(w)
n=len(d_old); print("old: warn >5: %d/%d, >10: %d/%d"%(sum(x>5 for x in d_old),n,sum(x>10 for x in d_old),n))
