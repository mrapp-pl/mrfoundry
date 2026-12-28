"""Explicit spacings: is the wall beside the hole accepted, hidden, or lost?"""

from hb import *

H = [1.0, 0.93, 0.86, 0.8, 0.73, 0.67, 0.6, 0.55, 0.5, 0.45, 0.4, 0.35, 0.3]
tot = collections.Counter()
print("wall R | per spacing", H)
for R in (4, 8, 16, 30):
    for w in (3, 5, 7, 9, 12):
        size = (max(0.06, (w + 2 * R + 25) / 1e3), max(0.06, (2 * R + 30) / 1e3))
        row = []
        for h in H:
            # low height keeps the grids small; the wall is flat along z. Depth limit is height/2.
            P, F = box_hole(w / 1e3, R / 1e3, size, height=max(0.02, 2.5 * w / 1e3))
            g = generate_voxel_grid(mesh(P, F), h / 1e3)
            e = g.wall_estimate
            t = mm(e.thickness_m)
            hid = mm(e.hidden_thickness_m)
            ok = abs(t - w) <= 2 * h
            hh = hid is not None and abs(hid - w) <= 2 * h
            s = "W" if ok else "h" if hh else "-"
            row.append(s)
            tot[s, h] += 1
            # predicted: exact depth rise over the window (box half width D+3h) along the medial line at most h
        print(f"{w:3} {R:3} | {' '.join(row)}", flush=True)
print({k: v for k, v in sorted(tot.items(), key=str)})
