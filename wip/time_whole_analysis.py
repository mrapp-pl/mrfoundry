import sys, time, math, resource, cProfile, pstats, numpy as np, trimesh
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.workflow import analyze_casting_model
from mrfoundry.workflow.hot_spots import analyze_hot_spots

R = trimesh.transformations.rotation_matrix
C = trimesh.creation


def J(p):
    o = np.cumsum([0] + [len(x.vertices) for x in p[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([x.vertices for x in p]),
        np.concatenate([x.faces + k for x, k in zip(p, o)]),
        merge_vertices=False,
    )


def T(m, d, a):
    m = m.copy()
    m.apply_transform(R(math.radians(d), a))
    return m


def two():
    b = C.uv_sphere(0.03, count=[67, 133])
    return J([b, T(b, 90, (1, 0, 0))])


def six():
    b = C.uv_sphere(0.03, count=[24, 46])
    return J([b] + [T(b, 17 * k, (1, k, 2)) for k in range(1, 6)])


def risers():
    p = [C.box(bounds=[(0, 0, 0), (1.0, 0.5, 0.04)])]
    for i in range(10):
        for j in range(5):
            x, y = 0.05 + 0.1 * i, 0.05 + 0.1 * j
            p.append(C.cylinder(0.03, segment=[(x, y, 0.02), (x, y, 0.12)], sections=48))
    return J(p)


n = sys.argv[1]
s = {"two": two, "six": six, "risers": risers}[n]()
h = {"two": 0.0025, "six": 0.0025, "risers": 0.005}[n]


def run():
    t = time.perf_counter()
    a = analyze_casting_model(s, h)
    u = time.perf_counter()
    z = analyze_hot_spots(a, s)
    v = time.perf_counter()
    m = a.modulus
    print(
        n,
        len(s.faces),
        "model %.1f s zones %.1f s total %.1f s" % (u - t, v - u, v - t),
        "A %.1f cm2 M %.2f mm" % (m.cooling_area_m2 * 1e4, m.modulus_m * 1e3),
        "peak %d MB" % (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        flush=True,
    )


if len(sys.argv) > 2:
    p = cProfile.Profile()
    p.runcall(run)
    pstats.Stats(p).sort_stats("tottime").print_stats(14)
else:
    run()
