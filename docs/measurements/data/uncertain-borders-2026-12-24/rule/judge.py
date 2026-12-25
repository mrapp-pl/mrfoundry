"""Counts for every candidate: unstable zones caught in every run / runs caught; stable zones quiet in every run / false runs."""
import json,os,numpy as np
tag=os.environ.get("TAG","cal"); J=json.load(open(f"raw/scores_{tag}.json")); D=json.load(open(f"raw/noise_{tag}.json"))
def rules(n):
    s={k:np.array(v) for k,v in J[n]["sc"].items()}; d=np.array(D[n]).transpose(2,0,1)   # zone, pose, wave
    a=s["below.5"]; m=d.max(2)
    return {"present":s["present"]>.1,"A>.10":a>.1,"A>.05":a>.05,"band>12":s["band"]>12,"band>18":s["band"]>18,"band>28":s["band"]>28,**{f"W>{q}":s["W"]>q for q in (4,5,6,7,8)},**{f"W>{q}|A":(s["W"]>q)|(a>.1) for q in (5,6,7,8)},**({"stake>1.5":s["stake"]>1.5} if "stake" in s else {}),
      "D>.08":m>.08,"D>.10":m>.1,"D>.12":m>.12,"D|A>.08":(m>.08)|(a>.08),"D|A>.10":(m>.1)|(a>.1),"D|A>.12":(m>.12)|(a>.12),"D1 |A>.10":(d[:,:,2]>.1)|(a>.1),"D|A>.10 any zone":np.broadcast_to(((m>.1)|(a>.1)).any(0),a.shape)}
for key in("S","N"):
    T={}
    for n in J:
        if n not in D: continue
        for name,w in rules(n).items():
            t=T.setdefault(name,dict(U=[0]*4,s=[0]*4,n=[0]*4))
            for z,S in enumerate(J[n][key]):
                c=t["U" if S>=.1 else "s" if S<=.05 else "n"]; c[0]+=1; c[1]+=bool(w[z].all() ); c[2]+=int(w[z].sum()); c[3]+=w[z].size
                if S<=.05 : t["quiet"]=t.get("quiet",0)+(not w[z].any())
    print("by",key)
    for name,t in T.items(): print("  %-17s unstable: always caught %d/%d, runs %d/%d | stable: always quiet %d/%d, false runs %d/%d | neither: runs warned %d/%d"%(name,t["U"][1],t["U"][0],t["U"][2],t["U"][3],t.get("quiet",0),t["s"][0],t["s"][2],t["s"][3],t["n"][2],t["n"][3]))
