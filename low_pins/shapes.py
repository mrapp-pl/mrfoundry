"""Ordinary shapes, invented. Every row: group, name, mesh arrays, list of features (kind, width, height, draft)."""
import sys,pickle; sys.path.insert(0,'PINS_DIR')
from cad import *
rng=np.random.default_rng(3143); out=[]
def rect(cx,cy,a,b): return np.array([(cx-a/2,cy-b/2),(cx+a/2,cy-b/2),(cx+a/2,cy+b/2),(cx-a/2,cy+b/2)])
def raised(P,z,h,draft):
    d=h*np.tan(np.radians(draft)); return loft(P,inset(P,d),z,z+h) if draft else prism(P,z,z+h)
GL={'L':[(0,0,'v'),(0,0,'h')],'T':[(.5,0,'v'),(0,1,'h')],'E':[(0,0,'v'),(0,0,'h'),(0,.5,'h'),(0,1,'h')],'H':[(0,0,'v'),(1,0,'v'),(0,.5,'h')],'I':[(.5,0,'v')],'F':[(0,0,'v'),(0,.5,'h'),(0,1,'h')]}
def letter(ch,x,y,H,w,z,h,draft):
    r=[]; W=.65*H
    for u,v,k in GL[ch]:
        c=(x+u*(W-w)+w/2,y+H/2,w,H) if k=='v' else (x+W/2,y+v*(H-w)+w/2,W,w)
        r.append(raised(rect(*c),z,h,draft))
    return r
def add(group,name,s,feat,**k):
    try: m=mesh(s,**k)
    except Exception as e: print('skip',name,repr(e)[:70]); return
    out.append((group,name,np.asarray(m.vertices_m),np.asarray(m.faces),feat))
for i in range(40):  # letters on a block or a plate
    t=float(rng.choice([10,15,25,40])); B=box((-60,-40,0),(60,40,t)); H=rng.uniform(6,14); w=H*rng.uniform(.12,.2); h=rng.uniform(.4,1.2); dr=float(rng.choice([0,0,5,10,15]))
    word=rng.choice(list(GL),4); L=[]
    for n,ch in enumerate(word): L+=letter(ch,-2.2*H+n*1.1*H,-H/2,H,w,t,h,dr)
    add('letters',f'letters{i}',fuse(B,*L),[('letter',w,h,dr)])
for i in range(40):  # pips and small pads
    t=float(rng.choice([10,15,25,40])); B=box((-60,-40,0),(60,40,t)); f=[];S=[]
    for n in range(4):
        w=rng.uniform(2,8); h=rng.uniform(.2,.6)*w; dr=float(rng.choice([0,0,3,5,10])); f.append(('pip',w,h,dr)); S.append(cone((-45+30*n,rng.uniform(-20,20),t),w/2,w/2-h*np.tan(np.radians(dr)),h))
    add('pips',f'pips{i}',fuse(B,*S),f)
for i in range(40):  # machining pads
    t=float(rng.choice([10,15,25,40])); B=box((-60,-40,0),(60,40,t)); f=[];S=[]
    for n in range(2):
        a,b=rng.uniform(12,45,2); h=rng.uniform(2,6); dr=float(rng.choice([0,2,5])); f.append(('pad',min(a,b),h,dr)); S.append(raised(rect(-30+60*n,0,a,b),t,h,dr))
    add('pads',f'pads{i}',fuse(B,*S),f)
for i in range(60):  # bosses, some with a bore and rounded foot
    t=float(rng.choice([12,20,30,50])); B=box((-60,-40,0),(60,40,t)); w=rng.uniform(12,50); h=rng.uniform(.2,1.2)*w; dr=float(rng.choice([0,1,2,3])); bore=rng.random()<.4
    s=fuse(B,cone((0,0,t),w/2,w/2-h*np.tan(np.radians(dr)),h)); ft=float(rng.choice([0,2,4]))
    try:
        if ft: s=fillet(s,ft,lambda q:np.all(abs(q[:,2]-t)<1e-6) and np.all(abs(q[:,0])<59.99) and np.all(abs(q[:,1])<39.99))
        if bore: s=cut(s,cone((0,0,-1),w/5,w/5,t+h+2))
    except Exception as e: print('fillet',i,repr(e)[:50]); continue
    add('bosses',f'bosses{i}',s,[('boss',w,h,dr,ft,bore)])
for i in range(60):  # low pins and ribs: the shapes of the issue
    sec=str(rng.choice(['square','rib','hex','round'])); w=rng.uniform(4,20); h=rng.uniform(.5,1.)*w; dr=float(rng.choice([0,0,1,2,3])); ft=float(rng.choice([0,0,.1,.15]))*w; tp=float(rng.choice([0,0,.1]))*w
    try: s=pin(sec,w,h,dr,ft,tp,base=(140,100,float(rng.choice([30,50]))),ln=3.)
    except Exception as e: print('pin',i,repr(e)[:50]); continue
    add('low pins',f'pin{i}',s,[(sec,w,h,dr,ft,tp)])
pickle.dump(out,open('PINS_DIR/ordinary.pkl','wb')); from collections import Counter; print(Counter(o[0] for o in out))
