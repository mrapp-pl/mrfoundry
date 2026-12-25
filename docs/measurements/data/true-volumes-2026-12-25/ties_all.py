from order import *; import order
rng=np.random.default_rng(2512+5*7); T=[]
for i,c in draw(2512+5,300):
    I=lambda a,b,k:k*int(rng.integers(math.ceil(a/k),b//k+1)); H=I(20,28,1); L=I(2*H,4*H,2); W=I(2*H,4*H,2); l=I(.8*H,min(L,2*H),2); w=I(.8*H,min(W,2*H),2); h=I(l,2*l,1); E=order.E=lu3(rng); q=(L,W,H,l,w,h)
    if i==0: chk=q
    sp,off=auto("plane",q); y=(L-l)/2*E/sp[0]-.5
    if abs(y-round(y))<1e-5: T.append(i)
r=[json.loads(l) for l in open("order_plane_0_1.jsonl")]; print("same draws:",tuple(r[0]["q"])==chk,"ties at",T,"status",{x["i"]:x.get("skipped","counted") for x in r if x["i"] in T},"last",max(x["i"] for x in r))
