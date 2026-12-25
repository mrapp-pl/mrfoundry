from cache import *; from scipy.optimize import linear_sum_assignment
def ring(z): return np.linalg.norm(np.subtract(z["pos"],z["core"]))  # 0 for a block, the radius for a ring
def match(c):
    """Per run the zone index (0-based) of every zone of run 0, or None if the hot spots vary."""
    rs=[d["rec"] for d in c["runs"]]
    if len({len(r) for r in rs})>1: return None
    out=[]
    for r in rs:
        D=np.array([[np.linalg.norm(np.subtract(a["core"],b["core"]))+3*abs(a["r"]-b["r"])+abs(ring(a)-ring(b)) for b in r] for a in rs[0]])
        i,j=linear_sum_assignment(D)
        if max(np.linalg.norm(np.subtract(rs[0][x]["core"],r[y]["core"])) for x,y in zip(i,j))>.15*c["diag"]: return None
        out.append(j)
    return out
def spread(v): return (max(v)-min(v))/float(np.median(v))
def klass(s): return "UNST" if s>=.10 else "stab" if s<=.05 else "neith"
def norm(c,A):
    """Volumes with the voxelization error of the whole casting taken out."""
    return A*c["V"]/np.array([d["args"][3].size*d["vox"] if "args" in d else c["V"] for d in c["runs"]])
def volumes(c,m,zones):
    """zones: per run the label array to count."""
    return np.array([np.bincount(z,minlength=len(j))[j]*d["vox"] for z,j,d in zip(zones,m,c["runs"])]).T
def getc(n): return pickle.load(open(f"cache/{n}.pkl","rb"))
if __name__=="__main__":
    from split import split
    tot={}
    for n in sys.argv[1:] or [*ISSUE,*EXTRA,*CAL]:
        c=getc(n); m=match(c)
        if m is None: print(n,"HOT SPOTS VARY",[len(d["rec"]) for d in c["runs"]]); continue
        if len(m[0])==1: print(n,"one hot spot"); continue
        A=volumes(c,m,[d["res"] for d in c["runs"]]); fix=[split(*args_of(d),below=.5) if "args" in d else d["res"] for d in c["runs"]]; F=volumes(c,m,fix)
        W=np.array([[d["rec"][j]["warn"] or 0 for j in mm] for d,mm in zip(c["runs"],m)]).T
        for z in range(len(A)):
            k=klass(spread(A[z])); kf=klass(spread(F[z])); tot[(k,kf)]=tot.get((k,kf),0)+1
            print("%-10s %d %-5s S=%4.1f%% (norm %4.1f%%) fix %-5s %4.1f%% | %s | present warns %d/%d"%(n,z,k,100*spread(A[z]),100*spread(norm(c,A)[z]),kf,100*spread(F[z])," ".join("%.0f"%x for x in A[z]),(W[z]>0).sum(),len(W[z])))
    print(tot)
