import sys; sys.path.insert(0,"packages/mrf-solid/tests")
import numpy as np, test_solidification_solver as t
for f in (.25,.5,.6,.7,.8,.9,.95,1.):
    h=np.asarray(t.hot_spot_history(f)); d=np.diff(h); s=np.count_nonzero(np.sign(d[1:])*np.sign(d[:-1])<0); print(f,h.shape,"turns",s,"largest rise K",round(float(d.max()),4))
