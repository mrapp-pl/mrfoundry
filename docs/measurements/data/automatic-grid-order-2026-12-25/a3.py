"""Exact rule on the continuous medial line: does the depth rise by more than h within D + 3 h?"""

import numpy as np

H = [1.0, 0.93, 0.86, 0.8, 0.73, 0.67, 0.6, 0.55, 0.5, 0.45, 0.4, 0.35, 0.3]
# medial curve between the plane x=0 and the circle radius R at (w+R, 0): x = d, (w+R-d)^2+y^2=(R+d)^2
for R in (4, 8, 16, 30):
    for w in (3, 5, 7, 9, 12):
        row = []
        for h in H:
            D = w / 2
            k = D + 3 * h
            # depth at offset y: d = ((w+R)^2 - R^2 + y^2)/(2(w+2R))
            rise = k * k / (2 * (w + 2 * R))
            row.append("W" if rise <= h else "h")
        print(f"{w:3} {R:3} | {' '.join(row)}")
