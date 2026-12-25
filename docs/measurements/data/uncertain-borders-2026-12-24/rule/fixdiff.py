"""Spread of the zones before and after dividing half a diagonal below the pass, both sets; time of the parts of the rule."""
from truth import *; from split import split; from walls import wallwidths
for tag,ns in(("issue+cal",[*ISSUE,*EXTRA,*CAL]),("held",HELD)):
    B,F=[],[]; ts,tw,tb=[],[],[]
    for n in ns:
        c=getc(n); m=match(c)
        if m is None: print(n,"varies"); continue
        fx=[]
        for d in c["runs"]:
            a=args_of(d); t=time.perf_counter(); fx.append(split(*a,below=.5)); t1=time.perf_counter(); wallwidths(d,a,d["res"].astype(np.int32)); ts.append(t1-t); tw.append(time.perf_counter()-t1); tb.append(d["t"])
        B+=[spread(x) for x in volumes(c,m,[d["res"] for d in c["runs"]])]; F+=[spread(x) for x in volumes(c,m,fx)]
    B,F=np.array(B),np.array(F)
    for nm,x in(("now",B),("fix",F)): print(tag,nm,"zones",len(x),"unstable",(x>=.1).sum(),"neither",((x>.05)&(x<.1)).sum(),"stable",(x<=.05).sum(),"median %.1f%% max %.1f%%"%(100*np.median(x),100*x.max()))
    print(tag,"worse by >2 points:",int((F>B+.02).sum()),"| time: hot spots %.0f s, split again %.0f s, W %.0f s"%(sum(tb),sum(ts),sum(tw)))
