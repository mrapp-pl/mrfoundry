from kit import *; import mine2; from mine import C,P8
f,h,_,_=C["steal1"]; vf=mesh_mm(f()); G=2*3**.5
for i,p in enumerate(P8):
    fl,R=field_of(vf,p,h); X=centers(fl)[1]@R; bar=(X[:,1]>56)&(abs(X[:,0]-90)<14); inc=(X[:,1]>25)&(abs(X[:,0]-90)<14)
    s="pose %s"%(p,)
    for b in (0,.5):
        a,k=run(fl,b); z=a.zones[fl.grid.mask]; A=k[0]; spots=[(s_.zone,np.array(centers_:=np.asarray(s_.position_m))@R*1e3) for s_ in a.hot_spots]
        zb=[q for q,x in spots if x[1]>56][0]; y=[x[1] for q,x in spots if q==zb][0]
        lv=[round(x*1e3/G,2) for x in hs._contact_passes(A[0],A[1],A[3],A[4],A[5])]
        s+=" | below %.1f: long bar metal (y 56..215) held by cube 2 %.0f%%, border at y=%.0f, hot spot y=%.0f"%(b,100*np.mean(z[bar]!=zb),X[inc&(z!=zb),1].max(),y)
    print(s,"passes/g",lv,"peaks/g",[round(q.inscribed_radius_m*1e3/G,2) for q in a.hot_spots],flush=True)
