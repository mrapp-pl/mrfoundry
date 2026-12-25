from fresh import *
# turned(): cell counts approach the true areas on average; no turn and no shift equals the aligned picture
for i,c in draw(5,6):
    g=c["g"]; tv,_=body(g,0,8); a=[turned(g,8,d,(.3,.6)) for d in range(1,90,2)]
    print(i,g,"casting %.3f riser %.3f"%tuple(np.mean([(x==b).sum() for x in a])/(2*tv[b]) for b in (1,3)))
