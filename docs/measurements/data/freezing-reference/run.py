import sys, time, math; sys.path[:0] = ['packages/mrf-solid/tests']
from test_solidification_solver import *
from mrfoundry.solid import NativeUpdateStep, Niyama, EvaluationTemperature
from exact import *
H = 1e-3
def metal(p, points=None):
    if isinstance(p, Piecewise):
        return alloy(k=p.k, c_p=p.c / 1e3, latent=p.latent / 1e3, freezing={p.ts: 1.0, p.tl: 0.0})
    T = np.linspace(p.t0, p.tinf, points); e = np.interp(T, p.Tn, p.e); h = np.interp(e, p.e, p.Hn)
    k = np.interp(e, p.e, p.K)
    pad = lambda v, s0, s1: {200.0: v[0] - s0 * (T[0] - 200), **dict(zip(T.tolist(), v.tolist())), 1300.0: v[-1] + s1 * (1300 - T[-1])}
    hh = pad(h + p.c * (T[0] - 200), p.c, p.c); hh = {t: v / 1e3 for t, v in hh.items()}
    return material("fictitious_alloy", [density(), entry("thermal_conductivity_w_per_m_k", pad(k, 0, 0)), entry("enthalpy_j_per_kg", hh),
        entry("liquidus_temperature_k", p.tl), entry("solidus_temperature_k", p.ts)], kind="alloy", family="cast_steel", thermal_model="enthalpy", reference_temperature_k=200.0)
def run(p, front, cells=None, h=H, points=None, sf=0.9, end=None, evals=(), hc=1e12, margin=5.2):
    """Until the solidus is ``front`` cells deep; the far side is adiabatic and untouched."""
    t = (front * h / p.es) ** 2 if end is None else end
    n = cells or math.ceil(margin * p.w * math.sqrt(t) / h); ids = [METAL] * n; ms = [metal(p, points)]; o = {} 
    sand = getattr(p, 'sand', None)
    if sand:
        ns = math.ceil(margin * math.sqrt(4 * sand[0] / sand[1]) * math.sqrt(t) / h); ids = [SAND] * ns + ids
        ms += [mold(k=sand[0], c_p=sand[1] / 1e3), interface(hc)]
        o = held()
    else: o = held(x_min=p.t0)
    ny = [Niyama(EvaluationTemperature(T, source="TODO(source)")) for T in evals]
    out = []
    for i, q in enumerate(ny or [None]):
        r = simulate_solidification(bar(ids, h), by_id(*ms), initial=InstantFill(p.tinf, sand[2] if sand else 300.0),
            settings=RunSettings(end_time_s=t, safety_factor=sf), outer=o, observers=[q] if q else [], update_step=NativeUpdateStep)
        if q: out.append(q.result)
    x = (np.arange(n) + .5) * h
    return dict(r=r, x=x, t=t, h=h, ts=r.solidification_time_s[-n:, 0, 0], tl=r.liquidus_time_s[-n:, 0, 0], T=r.outputs[-1].temperature_k[:, 0, 0], n=n, ny=out)
def windows(rel, m, edges=(5, 10, 20, 40, 80, 160, 320)):
    out = []
    for a, b in zip(edges, edges[1:]):
        v = rel[(m >= a) & (m < b)]; v = v[np.isfinite(v)]
        out.append((np.sqrt(np.mean(v**2)), np.max(np.abs(v)), np.mean(v)) if len(v) and b <= np.max(m[np.isfinite(rel)]) + 1.01 else (np.nan,) * 3)
    return out
def show(name, rel, m):
    w = windows(rel, m); r = [a[0] for a in w]
    print(f"  {name:22s} rms " + ' '.join(f'{v:8.1e}' for v in r) + '  order ' + ' '.join(f'{math.log2(a / b):5.2f}' for a, b in zip(r, r[1:])) + '  max ' + ' '.join(f'{v[1]:7.1e}' for v in w) + '  mean ' + ' '.join(f'{v[2]:8.1e}' for v in w), flush=True)
def report(name, p, R):
    m = R['x'] / R['h']
    print(f"{name}: range {p.tl - p.ts:.4g} K, latent {p.latent:.3g} J/m3, es {p.es:.5g} el {p.el:.5g}, mush {(p.el - p.es) / p.es:.3g} x/h cells, steps {R['r'].time_step.step_count}, cells {R['n']}")
    show('solidus time', R['ts'] / (R['x'] / p.es) ** 2 - 1, m); show('liquidus time', R['tl'] / (R['x'] / p.el) ** 2 - 1, m)
    loc = R['x'] ** 2 * (1 / p.es**2 - 1 / p.el**2); show('local solid. time', (R['ts'] - R['tl']) / loc - 1, m)
