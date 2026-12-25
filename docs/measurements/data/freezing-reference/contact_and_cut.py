from run import *
t0 = time.time()
# 1. contact with sand (fictitious, conducts like a chill), perfect contact
for tl in (940., 901.):
    p = Piecewise(30., 1e5, 3e7, 900., tl, 1000., sand=(8., 1e5, 300.)); R = run(p, 80); report(f'sand contact, range {tl-900}', p, R)
    T = R['r'].outputs[-1].temperature_k[:, 0, 0]; ns = len(T) - R['n']; xs = (np.arange(ns)[::-1] + .5) * R['h']
    # contact temperature from the two cells at the contact (equal flux through the half cells)
    a, b = T[ns - 1], T[ns]; Tc = (8 * a + 30 * b) / 38; print('  Tc exact', p.t0, 'run', Tc, ' sand max error K', np.abs(T[:ns] - (300 + (p.t0 - 300) * erfc(xs / math.sqrt(4 * 8e-5 * R['t'])))).max(), round(time.time() - t0, 1), flush=True)
    for hc in (1e4,1e6):
        q = run(p, 80, hc=hc); print('  h', hc, 'solidus time at 40 cells rel. to perfect', q['ts'][40] / R['ts'][40] - 1, 'estimate share', 1 / (hc * math.sqrt(R['ts'][40]) * ((1000 - p.t0) / p.f0 + math.sqrt(math.pi / 8e5))))
# 2. scaling: h and h/2 at the same number of cells give the same numbers
p = Piecewise(30., 1e5, 3e7, 900., 1000., 1050., t0=300.); A = run(p, 40); B = run(p, 40, h=H / 2); print('scaling', np.abs(A['T'] - B['T']).max(), np.nanmax(np.abs(4 * B['ts'] / A['ts'] - 1)))
# 3. time step
for sf in (1.0, .9, .45, .1): report(f'range 100, safety {sf}', p, run(p, 80, sf=sf))
# 4. cut: far end adiabatic, at margins
long = run(p, 40, margin=8)
for m in (5.2, 3., 2., 1.5, 1.2): q = run(p, 40, margin=m); print('margin', m, 'cells', q['n'], 'max dT K', np.abs(q['T'] - long['T'][:q['n']]).max(), 'solidus time rel', np.nanmax(np.abs(q['ts'] / long['ts'][:q['n']] - 1)), 'erfc', (p.tinf - p.T(m * p.w)), flush=True)
print(round(time.time() - t0, 1))
