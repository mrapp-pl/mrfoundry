import pickle,sys,numpy as np; from scipy.spatial.transform import Rotation
X=sys.path[0]; o=pickle.load(open(X+'/ordinary.pkl','rb')); r=[]
for i,(g,n,v,f,ft) in enumerate(o):
    rng=np.random.default_rng([3143,i]); q=np.array([np.roll(t,rng.integers(3)) for t in f])[rng.permutation(len(f))]
    r.append((g,n,v@Rotation.random(random_state=rng).as_matrix().T,q,ft))
pickle.dump(r,open(X+'/ordrot.pkl','wb'))
