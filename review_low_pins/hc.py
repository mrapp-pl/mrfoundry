from sh import *
import subprocess,collections
from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
from mrfoundry.workflow import analyze_casting_model
P=lambda x,y,w,h,z=.06,l=None:((x-(l or w)/2,y-w/2,z),(x+(l or w)/2,y+w/2,z+h))
cs={'pin 20x12':(B,P(.06,.06,.02,.012)),'pin 10x6':(B,P(.06,.06,.01,.006)),'rib 10x6':(B,P(.06,.06,.01,.006,l=.1)),'letters 3x2':(B,*[P(.02+.01*i,.06,.003,.002) for i in range(8)]),'pad 40x22':(B,P(.06,.06,.04,.022)),
'two blocks+pin':(B,((.12,.045,.015),(.2,.075,.045)),((.2,0,0),(.3,.12,.06)),P(.06,.06,.012,.007)),'dumbbell+letters':(((0,0,0),(.06,.06,.06)),((.06,.02,.02),(.12,.04,.04)),((.12,0,0),(.18,.06,.06)),P(.03,.03,.006,.004),P(.15,.03,.012,.007))}
for n,b in cs.items():
    M=S(u(*b)); h=analyze_casting_model(M).analysis.grid.max_spacing_m
    for q in (h,h/1.5,h/2.5):
        try: r=hot_spot_convergence(M,q)
        except Exception as e: print(n,repr(e)[:120]); continue
        print('%-18s h %.2f agrees %s confirmed %s'%(n,q*1e3,r.comparison.agrees,r.is_confirmed),[(w.quantity[:14],w.value and round(w.value*1e3,2)) for w in r.doubtful_warnings],flush=True)
