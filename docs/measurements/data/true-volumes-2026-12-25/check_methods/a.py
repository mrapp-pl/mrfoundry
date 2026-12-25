import sys,io,contextlib,time; HERE=__import__('os').path.dirname(__import__('os').path.abspath(__file__)); sys.path[:0]=['.',HERE]
with contextlib.redirect_stdout(io.StringIO()):
    from evaluate import *
    from moved3d import moved3
import own
C=dict(draw(SEED,NB*3)); FB={r['i']:r for r in fb}; O=dict(materials()); OR=load(str(D/"reg_off.jsonl"))
f2=lambda t:"%.2f/%.2f m %.2f"%(t[0],t[1],m(t[:2]))
def two(tag,i,fs=(4,8,16)):
    c,r=(C[i],FB[i]) if tag=="fresh" else (O[i],OR[i]); ms=r["ms"]; print(tag,i,c["g"],"ref4",f2(r["b"]),end=" | ",flush=True)
    for f in fs: t0=time.time(); print("own f%d"%f,f2(own.block2(c,ms,f)),"(%.0fs)"%(time.time()-t0),end=" | ",flush=True)
    o=2; a=a4.ids(c["g"],ms,1,o)[:,:,0]; v4=(FB[i] if tag=="fresh" else [q for q in old if q["i"]==i][0])["v4"][o]
    print("own-step v4 o2",f2(own.graph(c,a,moved(a,c["g"],o,ms))),"theirs",f2(v4),"own s",f2(own.graph(c,a,grid_only(a))),"theirs",f2(r["s"][o]),flush=True)
def grid_only(a): return Graph(np.ones(a.size),grid_links(a))
if __name__=="__main__":
    for x in sys.argv[1:]:
        t,i=x.split(":"); two(t,int(i))
