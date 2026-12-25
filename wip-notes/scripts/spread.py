import sys,time
import mrfoundry.analysis.hot_spots as H
import collections; LOG=[]
_o=H._peaks_and_passes
def _p(*q): r=_o(*q); LOG.append((len(q[0]),len(r[0]),len(r[1]))); return r
H._peaks_and_passes=_p
import h; from h import *; import a1,a2,a4,io,contextlib
P=a4.P
C={'I beam':a2.W['I beam'],'tall web':a2.W['tall web on beam'],'housing':a2.W['open housing'],'rib':a4.W['plate+rib']}
C.update({k:v for k,v in a1.W.items()} if hasattr(a1,'W') else {})
if len(sys.argv)>1: C={k:C[k] for k in sys.argv[1].split(',')}
for k,v in C.items():
    o=io.StringIO(); t=time.time()
    with contextlib.redirect_stdout(o): rs=report(k,bx(*v),P)
    print(LOG[-1],k,o.getvalue().strip().split('\n')[-1],'t %.1f'%sum(r['t'] for r in rs),'n',[len(r['pk']) for r in rs] if len({len(r['pk']) for r in rs})>1 else '',flush=True)
