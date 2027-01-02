import sys, os, importlib.util, importlib.abc

S = os.path.dirname(os.path.abspath(__file__))
if os.environ.get("MAIN"):

    class F(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            p = "mrfoundry.mesh."
            if name.startswith(p) and name[len(p) :] in ("fill_check", "generate", "resolution"):
                return importlib.util.spec_from_file_location(name, f"{S}/main/{name[len(p) :]}.py")

    sys.meta_path.insert(0, F())
import numpy as np, trimesh
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import generate, fill_check
from mrfoundry.mesh.generate import generate_voxel_grid

Q = "hidden_section_thickness_m"
LAST = []
_o = generate.sections_thinner_than


def spy(*a, **k):
    s = _o(*a, **k)
    LAST.append(s)
    return s


generate.sections_thinner_than = spy


def sm(v, f):
    return SurfaceMesh.from_arrays(np.asarray(v), np.asarray(f))


def relist(mesh, rng):
    f = rng.permutation(mesh.faces)
    t = rng.integers(3, size=(len(f), 1))
    return sm(mesh.vertices_m, np.take_along_axis(f, (t + np.arange(3)) % 3, axis=1))


def hidden(g):
    return [w for w in g.warnings if w.quantity == Q]


def ptri(c, T):
    "distance of points c to triangle T"
    a, b, d = T
    n = np.cross(b - a, d - a)
    n /= np.linalg.norm(n)
    best = np.full(len(c), np.inf)
    ins = np.ones(len(c), bool)
    for p, q in ((a, b), (b, d), (d, a)):
        e = q - p
        t = np.clip((c - p) @ e / (e @ e), 0, 1)
        best = np.minimum(best, np.linalg.norm(c - (p + t[:, None] * e), axis=1))
        ins &= (c - p) @ np.cross(n, e) >= 0
    return np.where(ins, np.abs((c - a) @ n), best)


def true_share(mesh, d, N=1_000_000, seed=5):
    T = mesh.triangles_m
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    A = np.linalg.norm(n, axis=1)
    m = -n / A[:, None]
    rng = np.random.default_rng(seed)
    i = rng.choice(len(T), N, p=A / A.sum())
    u = rng.random((N, 2))
    o = u.sum(1) > 1
    u[o] = 1 - u[o]
    p = T[i, 0] + u[:, :1] * (T[i, 1] - T[i, 0]) + u[:, 1:] * (T[i, 2] - T[i, 0])
    c = p + m[i] * d / 2
    thin = np.zeros(N, bool)
    for j in range(len(T)):
        k = np.flatnonzero(((m @ -m[j])[i] > np.cos(np.pi / 4)) & ~thin) if True else 0
        if len(k):
            thin[k] = ptri(c[k], T[j]) < d / 2
    return thin.mean()


U = 2.0**-8


def wedge(x=9.0, extra=0.0):
    p = (
        np.array(
            [(0, 0, 0), (22, 0, 0), (0, 14, 0), (22, 14, 0), (3, 2, 16), (x, 2, 16), (3, 9, 11)],
            float,
        )
        * U
    )
    h = trimesh.convex.convex_hull(p)
    return sm(h.vertices, h.faces)


_t = generate._FillSource.thinner_section
SH = []


def _w(self, *a):
    n = len(LAST)
    r = _t(self, *a)
    SH.extend(LAST[n:])
    return r


generate._FillSource.thinner_section = _w


def warnshare(m, h=None):
    SH.clear()
    g = generate_voxel_grid(m, h)
    return g, (SH[-1] if SH else None)


def wedgeL(L):
    p = (
        np.array(
            [(0, 0, 0), (L, 0, 0), (0, 14, 0), (L, 14, 0), (3, 2, 16), (9, 2, 16), (3, 9, 11)],
            float,
        )
        * U
    )
    h = trimesh.convex.convex_hull(p)
    return sm(h.vertices, h.faces)


def wedgeP(y=9.0, z=11.0, zt=16.0, y2=2.0):
    p = (
        np.array(
            [(0, 0, 0), (22, 0, 0), (0, 14, 0), (22, 14, 0), (3, y2, zt), (9, y2, zt), (3, y, z)],
            float,
        )
        * U
    )
    h = trimesh.convex.convex_hull(p)
    return sm(h.vertices, h.faces)


def web(h, tw=0.012, L=0.08, f=0.03):
    a = (L - tw) / 2
    m = t0.boxes_union_mesh(
        [
            ((0, 0, 0), (L, L, f)),
            ((a, 0, f), (a + tw, L, f + h)),
            ((0, 0, f + h), (L, L, 2 * f + h)),
        ]
    )
    return sm(m.vertices, m.faces)
