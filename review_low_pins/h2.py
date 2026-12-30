from sh import *
import subprocess,os
tall=((0,0,.06),(.02,.02,.072)); low=((.055,.055,.06),(.065,.065,.066))
for n,b in (('tall only',(B,tall)),('low2 only',(B,low)),('both2',(B,tall,low))):
    p=f'{n.replace(" ","_")}.stl'; M=S(u(*b)); trimesh.Trimesh(M.vertices_m*1e3,M.faces,process=False).export(p)
    for t in ('r18m','r18'):
        out=n.replace(' ','_')+t+'.mrcast'
        if os.path.exists(out): os.remove(out)
        m=f'/home/user/wt/{t}/.venv/bin/mrf'; subprocess.run([m,'import',p,'--unit','mm','-o',out],capture_output=True)
        r=subprocess.run([m,'analyze',out],capture_output=True,text=True)
        print('##',n,t,r.returncode); print('\n'.join(l for l in (r.stdout+r.stderr).splitlines() if any(k in l for k in('hint','warning','hinnest','error','usage'))))
