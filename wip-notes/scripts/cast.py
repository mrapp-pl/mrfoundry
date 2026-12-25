import numpy as np
from mrfoundry.geometry.t0 import boxes_union_mesh as u
def prof(parts):
    """Coaxial square sections along y: (length, side) or (length, side0, side1)."""
    st=[];y=0.;edges=[]
    for p in parts:
        st+=[(y,p[1]),(y+p[0],p[-1])]; edges.append((y,y+p[0])); y+=p[0]
    v=np.array([(sx*s/2,y,sz*s/2) for y,s in st for sx,sz in((-1,-1),(1,-1),(1,1),(-1,1))]);f=[]
    for k in range(len(st)-1):
        if st[k]==st[k+1]: continue
        for i in range(4):
            a,b,c,d=4*k+i,4*k+(i+1)%4,4*k+4+(i+1)%4,4*k+4+i; f+=[(a,c,b),(a,d,c)]
    n=4*(len(st)-1); f+=[(0,1,2),(0,2,3),(n,n+2,n+1),(n,n+3,n+2)]
    v/=1e3; f=np.array(f); t=v[f]
    used,inv=np.unique(f,return_inverse=True); v,f=v[used],inv.reshape(f.shape)
    vol=np.einsum('ij,ij->',v[f][:,0],np.cross(v[f][:,1],v[f][:,2]))/6
    return v,(f if vol>0 else f[:,::-1]),edges
c=lambda x,y,z,a,b,d:((x-a/2,y-b/2,z-d/2),(x+a/2,y+b/2,z+d/2))
def box(b):
    m=u([tuple(tuple(q/1e3 for q in p) for p in x) for x in b]); return m.vertices,m.faces
P={'C1':([(44,44),(12,18),(80,18.7),(46,46)],[1]),'C2':([(52,52),(15,23),(90,24.74),(42,42)],[1]),
'C3':([(60,60),(20,22),(70,24.78),(45,45)],[1]),'C4':([(42,42),(10,16),(100,20.16),(50,50)],[1]),
'C5':([(48,48),(25,20),(90,26.92),(55,55)],[1]),'C6':([(45,45),(110,17,27),(52,52)],[]),
'C7':([(50,50),(12,19),(50,21.6),(12,18),(60,22),(46,46)],[3]),
'C8':([(46,46),(10,18),(40,30),(10,17),(60,19),(40,40)],[1,3]),'C12':([(38,38),(130,21),(58,58)],[])}
C={}
for k,(p,n) in P.items():
    v,f,e=prof(p); C[k]=(v,f,1,[e[i] for i in n])
C['C9']=(*box([c(0,0,0,50,50,50),c(70,0,0,94,20,20),c(135,0,0,44,44,44),c(-31,0,0,14,19,19),c(-68,0,0,62,21.4,21.4),c(-120,0,0,46,46,46),c(0,60,0,22,72,22),c(0,114,0,40,40,40)]),0,[(-37,-25)])
C['C10']=(*box([c(0,0,0,60,40,40),c(0,45,0,60,52,14),c(0,76,0,60,12,12),c(0,107,0,60,52,14),c(0,152,0,60,40,40)]),1,[(70,82)])
C['C11']=(*box([c(x,y,0,40,40,40) for x in(0,120) for y in(0,120)]+[c(60,y,0,82,18,18) for y in(0,120)]+[c(x,60,0,18,82,18) for x in(0,120)]),1,[])
