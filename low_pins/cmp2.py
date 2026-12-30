import pickle
from collections import Counter
T=Counter(); s=lambda ws:[(q[:16],v and round(v*1000,2)) for q,v in ws]
for name in ('dfuzz','dfuzzb'):
    a=pickle.load(open(f'../{name}_old.pkl','rb')); b={}
    for p in range(4): b.update(pickle.load(open(f'{name}_new_{p}.pkl','rb')))
    for i,x in a.items():
        y=b[i]
        if x[0]=='shape': continue
        T['n']+=1; T[f'confirmed {x[3]} -> {y[3]}']+=1
        lost=[w for w in s(x[6]) if w not in s(y[6])]; T['a doubt lost']+=bool(lost)
        first=[w for w in s(x[5]) if w not in s(y[5])]; T['a warning at h/2 lost']+=bool(first)
        if lost or first or x[3]!=y[3]: print(name,i,'lost' if lost else '',x[3],'->',y[3],'h',x[0],x[1],'\n   h',s(y[4]),'\n   h/2',s(y[5]),'\n   doubts',s(x[6]),'->',s(y[6]))
print(dict(T))
