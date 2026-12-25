from run import *
from scipy.optimize import brentq as bq
import json
t0 = time.time(); keep = []
def mk(dT, tinf=1050.): return Piecewise(30., 1e5, 3e7, 900., 900. + dT, tinf, t0=300.)
def cells(p, d): return (p.el - p.es) / p.es * d
print('relative errors in %, cells 35-45 deep (solidus): median [min, max]; n = width of the freezing zone in cells at 40 cells depth')
cases = [(f'n={n}', mk(bq(lambda d: cells(mk(d), 40) - n, .3, 120))) for n in (1, 2, 4, 10)]
cases.append(('smooth', Smooth(30., 1e5, 6., .012, .03, 300., 1050.)))
for name, p in cases:
    print(f"{name}: range {p.tl - p.ts:.3g} K, latent {p.latent:.3g} J/m3")
    for f in (0., .1, .25, .5, .75, .9, 1.):
        T = p.ts + f * (p.tl - p.ts); e = p.eta(T) if 0 < f < 1 else (p.es if f == 0 else p.el)
        R = run(p, 60, evals=(T,), points=1501); q = R['ny'][0]; m = R['x'] / H; s = (m > 35) & (m < 45)
        g = lambda a: a[:, 0, 0]
        ex = dict(G=float(p.slope(e)) * e / R['x'], R=e**3 * float(p.slope(e)) / (2 * R['x'] ** 2), Ny=math.sqrt(2 * float(p.slope(e)) / e))
        er = {k: 100 * (g(v) / ex[k] - 1) for k, v in (('G', q.gradient_k_per_m), ('R', q.cooling_rate_k_per_s), ('Ny', q.niyama_sqrt_k_sqrt_s_per_m))}
        print(f"  T at {f:4.2f} of range  exact Ny {ex['Ny']:7.1f} " + '  '.join(f"{k} {np.median(v[s]):7.2f} [{v[s].min():7.1f},{v[s].max():7.1f}]" for k, v in er.items()) + f"  marked unusable {g(q.unusable)[s].mean():.0%} mixed {g(q.mixed_rate)[s].mean():.0%}", flush=True)
        for a in (10, 20, 40): keep.append((name, f, a, float(np.nanmedian(np.abs(er['Ny'][(m > a) & (m < 1.5 * a)])))))
print('median |error| of Ny in % at depth 10-15, 20-30, 40-60 cells')
for name, _ in cases:
    for f in (0., .1, .25, .5, .75, .9, 1.): print(name, f, [round(k[3], 2) for k in keep if k[0] == name and k[1] == f])
print(round(time.time() - t0, 1))
