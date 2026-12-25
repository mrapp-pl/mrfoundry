from run import *
t0 = time.time()
def Tprof(p, R):
    e = R['x'] / math.sqrt(R['t']); d = R['T'] - p.T(e); f = lambda a, b: np.sqrt(np.mean(d[(e > a) & (e < b)] ** 2))
    return f"T rms K: solid {f(0.2*p.es,.8*p.es):.2e} zone {f(.8*p.es,1.2*p.el):.2e} liquid {f(1.5*p.el,2.5*p.el):.2e} max {np.abs(d).max():.2e}"
s = Smooth(30., 1e5, 6., .012, .03, 300., 1050.)
for n in (1501, 151, 41):
    R = run(s, 160, points=n); report(f'smooth, table of {n}', s, R)
for f in (20, 40, 80, 160): print(f, Tprof(s, run(s, f, points=1501)), round(time.time() - t0, 1))
for tl in (1000., 910., 901.):
    p = Piecewise(30., 1e5, 3e7, 900., tl, 1050., t0=300.); report(f'range {tl-900}', p, run(p, 320 if tl == 1000 else 160))
    for f in (20, 40, 80, 160): print(f, Tprof(p, run(p, f)), round(time.time() - t0, 1), flush=True)
