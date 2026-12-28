"""Fictitious castings, mm. The expected thinnest wall was written down BEFORE any run. None: no clear answer."""

import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from models import *
from math import tan, radians

B = lambda: box((0, 0, 0), (120, 80, 40))
C = lambda: box((0, 0, 0), (100, 80, 40))
S = {}  # name: (builder, expected mm or None, what an engineer would say)


def a(n, b, w, why):
    S[n] = (b, w, why)


for d in (15, 30, 45):
    a(
        f"wedge {d} deg to a sharp edge",
        lambda d=d: prism([(0, 0, 0), (60, 0, 0), (60, 0, 60 * tan(radians(d)))], (0, 50, 0)),
        None,
        "runs to zero at the edge",
    )
a(
    "taper 10 to 14 mm over 200",
    lambda: prism([(0, 0, 0), (200, 0, 0), (200, 0, 14), (0, 0, 10)], (0, 100, 0)),
    10,
    "the thin end",
)
a("ellipsoid 40x80x140", lambda: "ell", None, "open question #2256: 40 or less")
a(
    "L 12 mm, fillet r10",
    lambda: fillet(
        fuse(box((0, 0, 0), (100, 60, 12)), box((0, 0, 0), (12, 60, 80))),
        10,
        lambda x, y, z: abs(x - 12) < 0.1 and abs(z - 12) < 0.1,
    ),
    12,
    "the arms",
)
a(
    "rib 6 mm, 8 tall on block",
    lambda: fuse(box((0, 0, 0), (100, 60, 40)), box((47, 0, 40), (53, 60, 48))),
    6,
    "the rib (#1060)",
)
a(
    "rib 6 mm, 40 tall on 30 mm plate",
    lambda: fuse(box((0, 0, 0), (120, 60, 30)), box((57, 0, 30), (63, 60, 70))),
    6,
    "the rib",
)
a("hole r8, 7 mm to side", lambda: cut(C(), cyl((15, 40, -1), 8, 50)), 7, "beside the hole")
a("hole r6, 9 mm to side", lambda: cut(C(), cyl((15, 40, -1), 6, 50)), 9, "beside the hole")
a(
    "two holes r12, 6 mm",
    lambda: cut(cut(B(), cyl((40, 40, -1), 12, 50)), cyl((70, 40, -1), 12, 50)),
    6,
    "between the holes",
)
a(
    "two holes r5, 4 mm",
    lambda: cut(cut(B(), cyl((40, 40, -1), 5, 50)), cyl((54, 40, -1), 5, 50)),
    4,
    "between the holes",
)
a(
    "two holes r12, 10 mm",
    lambda: cut(cut(B(), cyl((40, 40, -1), 12, 50)), cyl((74, 40, -1), 12, 50)),
    10,
    "between the holes",
)
a(
    "boss r8, 16 tall",
    lambda: fuse(box((0, 0, 0), (100, 80, 40)), cyl((50, 40, 40), 8, 16)),
    16,
    "the boss",
)
a(
    "short web 12 mm, 8 tall",
    lambda: fuse(
        box((0, 0, 0), (80, 80, 30)), box((34, 0, 30), (46, 80, 38)), box((0, 0, 38), (80, 80, 68))
    ),
    12,
    "the web",
)
a("plate 10 mm", lambda: box((0, 0, 0), (200, 150, 10)), 10, "the plate")
a(
    "flange turned part",
    lambda: rev([(20, 0), (60, 0), (60, 10), (32, 10), (32, 60), (20, 60)]),
    10,
    "flange 10, tube 12",
)
a(
    "cone frustum",
    lambda: rev([(0, 0), (40, 0), (15, 60), (0, 60)]),
    None,
    "solid bar that tapers, 30 to 80",
)
for n in (
    "hole r8, 7 mm to side",
    "L 12 mm, fillet r10",
    "wedge 45 deg to a sharp edge",
    "plate 10 mm",
):
    b, w, why = S[n]
    a("turned: " + n, lambda b=b: turn(b()), w, why)
T0 = {
    "T0 cube 50": (t0.cube(0.05), 50),
    "T0 plate 20": (t0.plate(0.02, 0.2, 0.15), 20),
    "T0 cylinder r25": (t0.cylinder(0.025, 0.1), 50),
    "T0 sphere r30": (t0.sphere(0.03), 60),
    "T0 L 20": (t0.l_junction(0.02, 0.1, 0.08), 20),
    "T0 T 20": (t0.t_junction(0.02, 0.12, 0.07, 0.08), 20),
    "T0 X 20": (t0.x_junction(0.02, 0.12, 0.08), 20),
}


def meshes():
    for n, (b, w, _) in S.items():
        s = b()
        if isinstance(s, str):
            m = trimesh.creation.icosphere(subdivisions=4)
            yield n, sm(m.vertices * [0.02, 0.04, 0.07], m.faces), w
        else:
            yield n, tess(s), w
    for n, (s, w) in T0.items():
        if s is None:
            continue
        yield n, s.mesh, w
