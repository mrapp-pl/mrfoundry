"""Exact freezing of a half space (docs/theory/freezing-reference.md). Fictitious alloys."""
import math
from dataclasses import dataclass
import numpy as np
from scipy.integrate import cumulative_simpson
from scipy.optimize import brentq
from scipy.special import erf, erfc, erfcx

@dataclass
class Piecewise:
    """H(T) of straight lines, constant k. face temperature t0, or sand (k, c, start) in contact."""
    k: float; c: float; latent: float; ts: float; tl: float; tinf: float; t0: float | None = None
    sand: tuple[float, float, float] | None = None
    def __post_init__(s):
        s.cm = s.c + s.latent / (s.tl - s.ts)
        s.w = math.sqrt(4 * s.k / s.c); s.wm = math.sqrt(4 * s.k / s.cm)
        if s.sand:
            ks, cs, tm = s.sand; js = math.sqrt(math.pi / (ks * cs))
            def g(tc):
                s.t0 = tc; s._solve(); return s.f0 - (tc - tm) / js
            brentq(g, tm + 1e-6 * (s.ts - tm), s.ts - 1e-6 * (s.ts - tm), xtol=1e-12, rtol=1e-15)
        else: s._solve()
        s.flux = s.k * s.slope(0.0)
    def _solve(s):
        r = math.sqrt(math.pi) / 2
        def parts(es):
            d0 = (s.ts - s.t0) / (s.w * r * erf(es / s.w)); ds = d0 * math.exp(-(es / s.w) ** 2)
            z = es / s.wm
            def mush(el): return ds * s.wm * r * (erfcx(z) - math.exp(-(el * el - es * es) / s.wm**2) * erfcx(el / s.wm)) - (s.tl - s.ts)
            hi = es + 40 * s.wm
            if mush(hi) <= 0: return d0, ds, None, None
            el = brentq(mush, es, hi, xtol=1e-18, rtol=1e-15)
            dl = ds * math.exp(-(el * el - es * es) / s.wm**2)
            return d0, ds, el, dl
        def f(es):
            d0, ds, el, dl = parts(es)
            if el is None: return s.tl - s.tinf      # never gets to the liquidus: too cold
            return s.tl + dl * s.w * r * erfcx(el / s.w) - s.tinf
        s.es = brentq(f, 1e-13 * s.w, 5 * s.w, xtol=1e-18, rtol=1e-15)
        s.d0, s.ds, s.el, s.dl = parts(s.es); s.f0 = s.k * s.d0
    def slope(s, e):
        e = np.asarray(e, float)
        return np.where(e < s.es, s.d0 * np.exp(-(e / s.w) ** 2), np.where(e < s.el, s.ds * np.exp(-(e * e - s.es**2) / s.wm**2), s.dl * np.exp(-(e * e - s.el**2) / s.w**2)))
    def T(s, e):
        e = np.asarray(e, float); r = math.sqrt(math.pi) / 2
        a = s.t0 + s.d0 * s.w * r * erf(e / s.w)
        b = s.ts + s.ds * s.wm * r * (erfcx(s.es / s.wm) - np.exp(-np.maximum(e * e - s.es**2, 0) / s.wm**2) * erfcx(np.maximum(e, 0) / s.wm))
        l = s.tinf - s.dl * s.w * r * np.exp(-np.maximum(e * e - s.el**2, 0) / s.w**2) * erfcx(e / s.w)
        return np.where(e < s.es, a, np.where(e < s.el, b, l))
    def eta(s, T): return brentq(lambda e: float(s.T(e)) - T, 1e-9 * s.w, 20 * s.w, xtol=1e-18, rtol=1e-15)

class Smooth:
    """k(eta), C(eta) smooth, with a bump of C between es and el; the alloy follows."""
    def __init__(s, k, c, bump, es, el, t0, tinf, kvar=0.3, n=400001):
        w = math.sqrt(4 * k / c); s.w = w; s.es, s.el, s.t0, s.tinf, s.c = es, el, t0, tinf, c
        e = s.e = np.linspace(0, 14 * w, n); z = (e - (es + el) / 2) / ((el - es) / 2)
        s.C = c * (1 + bump * np.where(abs(z) < 1, (1 - np.minimum(z * z, 1)) ** 4, 0))
        s.K = k * (1 + kvar * np.exp(-(e / w) ** 2))
        P = cumulative_simpson(e * s.C / (2 * s.K), x=e, initial=0); sh = np.exp(-P) / s.K
        J = cumulative_simpson(sh, x=e, initial=0); f0 = (tinf - t0) / J[-1]
        s.flux = f0; s.Tn = t0 + f0 * J; s.sl = f0 * sh; s.Hn = cumulative_simpson(s.C * s.sl, x=e, initial=0)
        s.ts, s.tl = float(s.T(es)), float(s.T(el))
        s.latent = float(np.interp(el, e, s.Hn) - np.interp(es, e, s.Hn) - c * (s.tl - s.ts))
    def T(s, e): return np.interp(e, s.e, s.Tn)
    def slope(s, e): return np.interp(e, s.e, s.sl)
    def eta(s, T): return brentq(lambda e: float(s.T(e)) - T, 0, s.e[-1])

if __name__ == "__main__":
    for tl in (1000., 910., 901.):
        p = Piecewise(30., 1e5, 3e7, 900., tl, 1050. , t0=300.)
        e = np.linspace(0, 12 * p.w, 2000001); T = p.T(e); F = p.k * p.slope(e)
        C = np.where((T > p.ts) & (T < p.tl), p.cm, p.c)
        # heat taken out of the metal by integrating H over depth, against 2 F0
        H = np.interp(T, [300, p.ts, p.tl, 1050], np.cumsum([0, p.c * (p.ts - 300), p.cm * (p.tl - p.ts), p.c * (1050 - p.tl)]))
        q = np.trapezoid(H[-1] - H, e); print(tl, p.es, p.el, 'mush width/depth', (p.el - p.es) / p.es, 'balance', q / (2 * F[0]) - 1, 'dT', np.abs(np.gradient(T, e) - p.slope(e))[5:-5].max() / p.d0)
    p = Piecewise(30., 1e5, 3e7, 900., 940., 1000., sand=(8., 1e5, 300.)); print('contact', p.t0, p.es, p.el, p.f0 * math.sqrt(math.pi / 8e5) + 300 - p.t0)
    s = Smooth(30., 1e5, 6., .012, .03, 300., 1050.); print('smooth', s.ts, s.tl, s.latent)
