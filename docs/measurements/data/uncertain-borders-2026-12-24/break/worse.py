"""What changes in ribbed2 / shaft2: raw and normalized volumes per pose and where the moved voxels lie (casting coordinates)."""
from kit import *; from new import match; import castings as CA
for n in sys.argv[1:]:
    vf,h,w=CA.casting(n); r={0:[],.5:[]}; info=[]
    for p in CA.POSES10:
        fl,R=field_of(vf,p,h); X=centers(fl)[1]; vx=fl.grid.voxel_volume_m3*1e6; zs=[]
        for b in r:
            a,k=run(fl,b); r[b].append((a.zones,X,R,fl)); zs.append(a.zones[fl.grid.mask])
        A=k[0]; d=float(np.linalg.norm(A[6])); lv=[x/d for x in hs._contact_passes(A[0],A[1],A[3],A[4],A[5])]; mv=zs[0]!=zs[1]; v=A[1][mv]/d; Y=(X@R)[mv]
        info.append((len(X)*vx,lv,np.percentile(v,[5,50,95]) if mv.any() else None,mv.sum()*vx,np.percentile(Y,[5,95],axis=0).round(0).tolist() if mv.any() else None,(vx*1e3)**(1/3),[s.inscribed_radius_m/d for s in a.hot_spots]))
    print("==",n,"h",h,"wall",w,"bbox",vf[0].min(0).round(1),vf[0].max(0).round(1),"V %.1f"%vf[2])
    for b in r:
        m=match(r[b]); V=np.array([np.bincount(z[z>0])[1:][j]*f.grid.voxel_volume_m3*1e6 for (z,_,_,f),j in zip(r[b],m)])
        print(b); [print("   ",CA.POSES10[i],V[i].round(1),"norm",(V[i]*vf[2]/info[i][0]).round(1)) for i in range(len(V))]
    for p,i in zip(CA.POSES10,info): print("  ",p,"tot %.1f passes/g %s peaks/g %s moved %.1f value/g %s box %s"%(i[0],np.round(i[1],2),np.round(i[6],2),i[3],None if i[2] is None else i[2].round(2),i[4]))
