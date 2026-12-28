import sys

sys.argv = ["x", "9"]
src = open(sys.path[0] + "/exp.py").read().split("for k,(n,m,w)")[0]
exec(src)
G.estimate_thinnest_wall = B
for n in ("two holes r12, 6 mm", "two holes r5, 4 mm", "two holes r12, 10 mm"):
    m = tess(S[n][0]())
    rng = np.random.default_rng(3)
    for i in range(8):
        t = time.time()
        g = G.generate_voxel_grid(relist(m, rng))
        print(n, info(g, time.time() - t), flush=True)
    for p in g.estimate_passes:
        print(
            "   ",
            p.shape,
            round(p.spacing_m * 1e3, 2),
            p.thinnest_wall_m * 1e3,
            p.hidden_thickness_m and p.hidden_thickness_m * 1e3,
        )
