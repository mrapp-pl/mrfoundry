import sys

sys.path.insert(0, "packages/mrf-mesh/tests")
sys.argv = ["x", "none", "0"]
exec(open(__file__.replace("hot_spots_new", "guard_new")).read().split("rng=np.random")[0])
import test_generate as g
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.analysis.modulus import casting_modulus

S = {
    "boss 35 on block": g._block_with_square_boss(0.035),
    "cylinder 40 on box": g._box_with_cylinder(),
}
for n in ("oblique hole 7", "neck 12"):
    (P, F), _ = G["walls"][n]
    S[n] = SurfaceMesh.from_arrays(P * 1e-3, F)
for n, m in S.items():
    r = generate_voxel_grid(m)
    h = find_hot_spots(distance_field_m(r.grid))
    print(
        n,
        r.grid.shape,
        f"h {r.grid.max_spacing_m * 1e3:.2f}",
        "wall %.1f" % (r.thinnest_wall_m * 1e3),
        [w.quantity for w in r.warnings],
        f"M {casting_modulus(r.grid, m).modulus_m * 1e3:.3f}",
        "hot spots",
        [
            (
                tuple(round(float(x) * 1e3, 1) for x in s.position_m),
                round(s.inscribed_radius_m * 1e3, 1),
            )
            for s in h.hot_spots
        ],
    )
