"""One small fictitious example for each open question in README.md.

uv run python studies/open-decisions/examples.py            # all, a few minutes
uv run python studies/open-decisions/examples.py 2211 2213  # some

Every casting and every value is invented. Nothing is stored in the repository.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import trimesh

WORK = Path(tempfile.mkdtemp(prefix="open-decisions-"))
TURNS = 12
"""Random orientations per solid."""


def box(size_mm: tuple[float, ...], corner_mm: tuple[float, ...] = (0, 0, 0)) -> trimesh.Trimesh:
    solid = trimesh.creation.box(size_mm)
    solid.apply_translation(np.array(size_mm) / 2 + np.array(corner_mm))
    return solid


def mrf(*args: str) -> str:
    """Output of the program, errors included."""
    run = subprocess.run(["mrf", *args], capture_output=True, text=True, cwd=WORK, check=False)
    return run.stdout + run.stderr


def project(name: str, *bodies: trimesh.Trimesh) -> str:
    """A project with the bodies, from a binary STL file as CAD programs write it."""
    trimesh.util.concatenate(list(bodies)).export(WORK / f"{name}.stl")
    return mrf("import", f"{name}.stl", "-o", f"{name}.mrcast", "--unit", "mm", "--force")


def show(text: str, *patterns: str) -> None:
    for line in text.splitlines():
        if any(re.search(p, line, re.I) for p in patterns):
            print("   ", line.strip()[:420])


def surface(solid: trimesh.Trimesh, turn: np.ndarray | None = None):  # type: ignore[no-untyped-def]
    """The surface mesh of the program, in meters."""
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

    points = np.asarray(solid.vertices) * 1e-3
    if turn is not None:
        points = points @ turn.T
    return SurfaceMesh(vertices_m=points, faces=np.asarray(solid.faces))


def turns(count: int = TURNS) -> list[np.ndarray]:
    rng = np.random.default_rng(1)
    return [
        trimesh.transformations.random_rotation_matrix(rng.random(3))[:3, :3] for _ in range(count)
    ]


def gap() -> None:
    """#2210: a riser on a cube with a gap of 0 and of 0.01 mm."""
    for gap_mm in (0.0, 0.01, 0.5):
        project("gap", box((60, 60, 60)), box((60, 60, 30), (0, 0, 60 + gap_mm)))
        print("  gap", gap_mm, "mm")
        show(mrf("analyze", "gap.mrcast", "--spacing-mm", "2"), "modulus", "area", "warning")


def zones() -> None:
    """#2211: two separate boxes, moduli of the zones on the automatic grid."""
    project("zones", box((57, 32, 38)), box((28, 50, 26), (100, 0, 0)))
    show(mrf("analyze", "zones.mrcast"), "spacing", "modulus", "warning")
    show(mrf("hot-spots", "zones.mrcast"), "zone", "V =", "volumes", "warning")
    print("  exact: 6.657 mm and 5.309 mm")
    rng, worst = np.random.default_rng(5), 0.0
    for k, turn in enumerate(turns(24)):
        first, second = np.round(rng.uniform(20, 60, (2, 3)))
        bodies = [box(tuple(first)), box(tuple(second), (first[0] + 40, 0, 0))]
        if k % 2:
            matrix = np.eye(4)
            matrix[:3, :3] = turn
            for body in bodies:
                body.apply_transform(matrix)
        project("pair", *bodies)
        mrf("analyze", "pair.mrcast")
        text = mrf("hot-spots", "pair.mrcast")
        found = sorted(float(m) for m in re.findall(r"zone \d+:.*?M = ([\d.]+) mm", text))
        exact = sorted(body.volume / body.area for body in bodies)
        assert len(found) == 2
        worst = max(worst, *(abs(m / e - 1) for m, e in zip(found, exact, strict=True)))
    print(f"  24 random pairs, half of them turned: largest error of a zone modulus {worst:.2%}")


GATING = """
metal_level_m = {metal}
gate_level_m = {gate}
gating_mass_kg = 0.0
mold_class = "sand"
density_liquid_kg_per_m3 = {{ value = 7000.0 }}
density_solid_kg_per_m3 = {{ value = 7000.0 }}
loss_coefficient = {{ value = 0.5 }}
gravity_m_per_s2 = {{ value = 10.0 }}
pour_time.manual.pour_time_s = 5.0
[gating_ratio]
ratio = [1, 2, 2]
system_type = "unpressurized"
[velocity_limit]
velocity_limit_m_per_s = {{ value = 0.5 }}
verified = false
[[ingates]]
point_m = {ingate}
"""


def gating(name: str, metal_m: float, gate_m: float, ingate_m: list[float]) -> str:
    """The gating calculation with fictitious values."""
    mrf("set-mold", f"{name}.mrcast", "--top", "+z")
    text = GATING.format(metal=repr(metal_m), gate=repr(gate_m), ingate=ingate_m)
    (WORK / "gating.toml").write_text(text)
    return mrf("gating", f"{name}.mrcast", "--inputs", "gating.toml")


GATING_LINES = ("effective head from", "filled volume", "volume flow", "^choke area:", "ingate 1:")


def level() -> None:
    """#2212: a level typed as the nominal size of the casting."""
    for size, corner, metal, gate in (
        ((100, 100, 40), 20.1, 0.2, 0.0201),
        ((100, 100, 30.1), 0, 0.0301, 0.0),
        ((100, 100, 30.1), 0, 0.0302, 0.0),
    ):
        project("level", box(size, (0, 0, corner)))
        print(f"  casting from {corner} to {corner + size[2]} mm, metal {metal} m, gate {gate} m")
        point = [0.0, 0.05, corner * 1e-3 + 0.005]
        show(gating("level", metal, gate, point), *GATING_LINES[:4], "below|cannot fill|error")


def ingate() -> None:
    """#2213: two separate castings, an ingate on the small one only."""
    small, large = box((40, 40, 30)), box((80, 80, 30), (100, 0, 0))
    for name, bodies in (("both", (small, large)), ("small", (small,))):
        project(name, *bodies)
        print("  " + name)
        show(gating(name, 0.2, 0.0, [0.0, 0.02, 0.01]), *GATING_LINES, "warning")


def smoothing() -> None:
    """#2214: a curve that cools at 2 K/s everywhere."""
    from mrfoundry.analysis.thermal_analysis import moving_average

    def rates(t: np.ndarray, temperature: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        mean = moving_average(temperature, 3)
        return np.gradient(mean, t), np.gradient(mean, moving_average(t, 3))

    whole = np.arange(0.0, 41.0)
    for name, t in (
        ("every second", whole),
        ("one point missing", np.delete(whole, 20)),
        ("1 s, then 10 s", np.r_[np.arange(0.0, 11.0), np.arange(20.0, 101.0, 10.0)]),
    ):
        now, mean_time = rates(t, 1500.0 - 2.0 * t)
        print(f"    {name}: today {now.min():.2f} to {now.max():.2f} K/s,", end=" ")
        print(f"with the mean time {mean_time.min():.2f} to {mean_time.max():.2f} K/s")


def tessellation() -> None:
    """#2215: round solids in STEP, volume and modulus against the exact ones."""
    from OCP.BRepPrimAPI import (
        BRepPrimAPI_MakeCylinder,
        BRepPrimAPI_MakeSphere,
        BRepPrimAPI_MakeTorus,
    )

    from mrfoundry.cad.step_io import write_step

    pi = np.pi
    for name, shape, volume, area in (
        ("sphere r 50", BRepPrimAPI_MakeSphere(0.05), 4 / 3 * pi * 50**3, 4 * pi * 50**2),
        (
            "torus 100/20",
            BRepPrimAPI_MakeTorus(0.1, 0.02),
            2 * pi**2 * 100 * 20**2,
            4 * pi**2 * 100 * 20,
        ),
        (
            "rod r 10, 3000 long",
            BRepPrimAPI_MakeCylinder(0.01, 3.0),
            pi * 100 * 3000,
            2 * pi * 10 * 3010,
        ),
    ):
        write_step(shape.Shape(), WORK / "round.step")
        text = mrf("import", "round.step", "-o", "round.mrcast", "--force")
        print(f"  {name}: exact V = {volume / 1e3:.5g} cm3, M = {volume / area:.4g} mm")
        show(text, "volume", "warning")
        show(mrf("analyze", "round.mrcast", "--spacing-mm", "4"), "^modulus:", "warnings:")
    bore()


def bore() -> None:
    """#2215: a block with a round bore, which the facets make too narrow."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    from mrfoundry.cad.step_io import write_step

    axis = gp_Ax2(gp_Pnt(0.03, 0.03, 0.0), gp_Dir(0, 0, 1))
    tool = BRepPrimAPI_MakeCylinder(axis, 0.025, 0.2).Shape()
    shape = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(0.06, 0.06, 0.2).Shape(), tool).Shape()
    write_step(shape, WORK / "bore.step")
    exact = 60 * 60 * 200 - np.pi * 25**2 * 200
    print(f"  block 60 x 60 x 200 mm, bore 50 mm: exact V = {exact / 1e3:.5g} cm3")
    show(mrf("import", "bore.step", "-o", "bore.mrcast", "--force"), "volume", "warning")


def versions() -> None:
    """#2216: two analyses, what the file says about the versions."""
    import json
    import zipfile

    project("versions", box((40, 40, 40)))
    mrf("analyze", "versions.mrcast")
    mrf("analyze", "versions.mrcast", "--spacing-mm", "5")
    with zipfile.ZipFile(WORK / "versions.mrcast") as archive:
        provenance = json.loads(archive.read("provenance.json"))
    print("    steps:", [s["name"] for s in provenance["steps"]])
    print("    fields of a step:", sorted(provenance["steps"][-1]))
    print("    parameters of the last analysis:", provenance["steps"][-1]["parameters"])
    print("    versions, one set for the file:", len(provenance["tool_versions"]))


def walls(
    solid: trimesh.Trimesh, spacing_mm: list[float] | None, count: int = TURNS, **options: float
) -> str:
    """Thinnest wall in random orientations."""
    from mrfoundry.mesh import generate_voxel_grid

    values, stated, warned, outside, missing, cells = [], [], 0, 0, 0, []
    exact = options.pop("exact_mm")
    for turn in turns(count):
        spacing = None if spacing_mm is None else [1e-3 * s for s in spacing_mm]
        grid = generate_voxel_grid(surface(solid, turn), spacing, **options)
        wall, plus = grid.thinnest_wall_m, grid.thinnest_wall_uncertainty_m
        if wall is None:
            missing += 1
            warned += bool(grid.warnings)
            continue
        values.append(1e3 * wall)
        stated.append(1e3 * (plus or 0.0))
        warned += bool(grid.warnings)
        outside += plus is not None and abs(1e3 * wall - exact) > 1e3 * plus and not grid.warnings
        cells.append(int(np.prod(grid.grid.shape)))
    k = int(np.argmin(values))
    return (
        f"exact {exact} mm, found {min(values):.4g} to {max(values):.4g} mm, "
        f"smallest {values[k]:.4g} +- {stated[k]:.3g}, with a warning {warned}/{count}, "
        f"wrong without a warning {outside}/{count}, no value {missing}/{count}, "
        f"cells {min(cells):,} to {max(cells):,}"
    )


def unequal() -> None:
    """#2255: a 20 mm cube on voxels with unequal edges."""
    for edges in ([2.0, 2.0, 2.0], [1.0, 2.0, 2.0], [0.4, 2.0, 2.0], [0.24, 2.0, 2.0]):
        print(f"    edges {edges} mm:", walls(box((20, 20, 20)), edges, count=200, exact_mm=20.0))


def rib(base_mm: float, top_mm: float) -> trimesh.Trimesh:
    """A block of 80 x 80 x 40 mm with a rib 60 mm high that gets thinner toward its top."""
    b, t = base_mm / 2, top_mm / 2
    outline = [(-40, 0), (40, 0), (40, 40), (b, 40), (t, 100), (-t, 100), (-b, 40), (-40, 40)]
    cap = [(0, 1, 3), (1, 2, 3), (0, 3, 6), (0, 6, 7), (3, 4, 5), (3, 5, 6)]
    points = [(*p, 0) for p in outline] + [(*p, 80) for p in outline]
    faces = [(i, k, j) for i, j, k in cap] + [(i + 8, j + 8, k + 8) for i, j, k in cap]
    for i in range(8):
        j = (i + 1) % 8
        faces += [(i, j, j + 8), (i, j + 8, i + 8)]
    solid = trimesh.Trimesh(points, faces)
    assert solid.is_volume
    return solid


def taper() -> None:
    """#2256: slowly tapering bodies on the automatic grid, and ribs with draft."""
    for axes in ((40, 40, 40), (40, 80, 140), (40, 40, 160)):
        solid = trimesh.creation.icosphere(subdivisions=4, radius=0.5)
        solid.apply_scale(axes)
        print(f"    axes {axes} mm:", walls(solid, None, count=30, exact_mm=40.0))
    for base, top in ((10, 10), (10, 6), (14, 6)):
        print(f"    rib {base} to {top} mm:", walls(rib(base, top), None, exact_mm=float(top)))


def corner() -> None:
    """#2321: a solid with acute corners on the automatic grid, today and with a lower limit."""
    from mrfoundry.mesh import generate

    points = np.array([[0, 0, 0], [50, 0, 0], [0, 50, 0], [0, 0, 50.0]])
    solid = trimesh.Trimesh(points, [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    # Diameter of the largest ball inside: 6 V / A.
    exact = round(6 * solid.volume / solid.area, 2)
    today = generate.EDGE_GROWTH_RATE
    for rate in (today, 0.2):
        generate.EDGE_GROWTH_RATE = rate  # type: ignore[misc]
        angle = np.degrees(2 * np.arcsin(rate))
        print(f"    a wall opens by less than {angle:.0f} degrees; at most 1 million cells")
        print("     corner:", walls(solid, None, exact_mm=exact, max_cells=1_000_000))
        for leg in (30.0, 120.0):
            other = trimesh.Trimesh(points * [1, 1, leg / 50], solid.faces)
            ball = round(6 * other.volume / other.area, 2)
            text = walls(other, None, exact_mm=ball, max_cells=1_000_000)
            print(f"     corner, third leg {leg:.0f} mm:", text)
        for base, top in ((10, 10), (10, 6), (14, 6)):
            print(f"     rib {base} to {top} mm:", walls(rib(base, top), None, exact_mm=float(top)))
    generate.EDGE_GROWTH_RATE = today  # type: ignore[misc]
    matrix = np.eye(4)
    matrix[:3, :3] = turns(1)[0]
    solid.apply_transform(matrix)
    project("corner", solid)
    for options in ([], ["--thinnest-wall-mm", "21"]):
        begin = time.perf_counter()
        text = mrf("analyze", "corner.mrcast", *options)
        print(f"    mrf analyze {' '.join(options)}: {time.perf_counter() - begin:.0f} s")
        show(text, "^spacing", "^thinnest", "^modulus:", "^warnings:")


def round_riser() -> trimesh.Trimesh:
    """A cylinder of 64 facets, diameter 40 mm. The false reports depend on its place."""
    solid = trimesh.creation.cylinder(20, 60, sections=64)
    solid.apply_translation((295, 25, 30))
    return solid


def overlap() -> None:
    """#2257: a riser box that only touches a box, turned, from a binary STL file."""
    from mrfoundry.geometry import shells
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

    found, volumes = 0, []
    for k, turn in enumerate(turns()):
        bodies = [box((100, 100, 40)), box((50, 50, 60), (25, 25, 40))]
        matrix = np.eye(4)
        matrix[:3, :3] = turn
        for body in bodies:
            body.apply_transform(matrix)
        text = project("overlap", *bodies)
        hit = "overlap" in text.lower()
        found += hit
        if hit and len(volumes) == 0:
            volumes.append(k)
            show(text, "volume", "overlap")
            show(mrf("analyze", "overlap.mrcast", "--spacing-mm", "5"), "^modulus:")
            show(gating("overlap", 0.5, 0.0, [0.0, 0.0, 0.0]), "error", "^casting mass", "^choke")
    print(f"    reported as overlapping: {found} of {TURNS}; right: V = 550 cm3, M = 11.46 mm")
    today = shells._PIERCE_TOLERANCE_FRACTION
    for fraction in (today, 1e-6, 1e-5):
        shells._PIERCE_TOLERANCE_FRACTION = fraction  # type: ignore[misc]
        for name, lower, upper, depths_mm in (
            ("box on box", box((100, 100, 40)), box((50, 50, 60)), (0.0, 0.001, 0.01, 0.1)),
            ("round riser on a long plate", box((800, 100, 30)), round_riser(), (0.0, 0.001, 0.01)),
        ):
            row = []
            for depth_mm in depths_mm:
                raised = upper.copy()
                raised.apply_translation((25, 25, lower.bounds[1][2] - depth_mm))
                pair = trimesh.util.concatenate([lower, raised])
                hits = 0
                for turn in turns(40):
                    # Single precision, as in a binary STL file.
                    points = (np.asarray(pair.vertices) @ turn.T).astype(np.float32)
                    faces = np.asarray(pair.faces)
                    mesh = SurfaceMesh.from_arrays(points.astype(np.float64) * 1e-3, faces)
                    hits += bool(shells.overlapping_shells(mesh, shells.find_shells(mesh)))
                row.append(f"{depth_mm} mm: {hits}/40")
            print(f"    limit {fraction:g}, {name}, reported at depth", ", ".join(row))
    shells._PIERCE_TOLERANCE_FRACTION = today  # type: ignore[misc]


def main() -> None:
    chosen = sys.argv[1:] or list(EXAMPLES)
    for number in chosen:
        function = EXAMPLES[number]
        print(f"#{number}: {(function.__doc__ or '').split(': ', 1)[1]}")
        begin = time.perf_counter()
        function()
        print(f"  ({time.perf_counter() - begin:.0f} s)\n", flush=True)


EXAMPLES: dict[str, Callable[[], None]] = {
    "2210": gap,
    "2211": zones,
    "2212": level,
    "2213": ingate,
    "2214": smoothing,
    "2215": tessellation,
    "2216": versions,
    "2255": unequal,
    "2256": taper,
    "2257": overlap,
    "2321": corner,
}

if __name__ == "__main__":
    main()
