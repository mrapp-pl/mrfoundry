import subprocess as sp,numpy as np
P={w:sp.Popen([f"/home/user/wt-{w}/.venv/bin/python","srv.py"],stdin=sp.PIPE,stdout=sp.PIPE,text=True) for w in "nu"}
for p in P.values():
    while p.stdout.readline().strip()!="ready": pass
T={w:[] for w in P}
for i in range(80):
    for w in ("nu" if i%2 else "un"): P[w].stdin.write("x\n"); P[w].stdin.flush(); T[w].append(float(P[w].stdout.readline()))
for p in P.values(): p.stdin.close(); p.wait()
print({w:"median %.3f p10 %.3f ms"%(1e3*np.median(T[w]),1e3*np.percentile(T[w],10)) for w in T},"paired ratio u/n %.3f"%np.median(np.array(T["u"])/np.array(T["n"])))
