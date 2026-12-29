import sys; sys.argv=[sys.argv[0]]
import re
src=open("cases.py").read().replace("/home/user/wt-p/","/home/user/wt-u/"); exec(src)
import time,json
def go(ids,ma,ou,long,sf=None,step=NativeUpdateStep):
    a=time.perf_counter(); r=simulate_solidification(t.grid(ids,(3e-3,)*3),ma,initial=FILL,settings=RunSettings(end_time_s=4000.,stop_when_solid=True,safety_factor=sf,long_mold_steps=long),outer=ou,update_step=step); return r,time.perf_counter()-a
rows=[]
for name,ids,ma,ou in cases():
    a,ta=go(ids,ma,ou,False); b,tb=go(ids,ma,ou,True)
    x,y=np.asarray(a.solidification_time_s),np.asarray(b.solidification_time_s); q=np.isfinite(x); l=b.provenance["time_step"]["long_mold_steps"]
    heat=float(np.isin(ids,(M,R)).sum())*2.7e-8*7000*(2.5e5+42500); o=b.outputs[-1]
    per="; ".join("%s %+.3f"%(n,100*(y[q&(ids==k)].max()/x[q&(ids==k)].max()-1)) for k,n in((M,"casting"),(R,"riser")) if (ids==R).any())
    lo,hi=min(float(np.nanmin(o.temperature_k)) for o in b.outputs),max(float(np.nanmax(o.temperature_k)) for o in b.outputs)
    print("| %s | %.2f | %s | %+.3f | %+.3f | %.2f | %s | %.0e | %s |"%(name,x[q].max(),l and l["ratio"],100*(y[q].max()/x[q].max()-1),100*(y[q].mean()/x[q].mean()-1),100*np.percentile(abs(y-x)[q]/x[q],99),per,abs(o.stored_heat_change_j-o.outer_heat_j)/heat, sorted(set(w.quantity for w in a.warnings))==sorted(set(w.quantity for w in b.warnings))),flush=True)
