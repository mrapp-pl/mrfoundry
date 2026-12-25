"""Volume and modulus of models with triangles that face the wrong way (issue #2520)."""

from pathlib import Path

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.modulus import MODULUS_REFERENCE_VOLUME_QUANTITY
from mrfoundry.geometry import ImportWarningCode, SurfaceMesh
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.mesh.fill_check import SURFACE_ORIENTATION_QUANTITY, VOLUME_DEVIATION_QUANTITY
from mrfoundry.workflow.distance_analysis import CastingModelAnalysis, analyze_casting_model

SPACING_M = 2e-3

# Fictitious blocks with a sunk riser: the shapes of the issue, in millimeters.
SHAPES = {
    "672-cm3": ([[0, 0, 0], [120, 80, 40]], [[30, 10, 0], [90, 70, 120]], 672e-6),
    "234-cm3": ([[0, 0, 0], [100, 60, 30]], [[35, 15, 10], [65, 45, 90]], 234e-6),
}


def _analyze(
    folder: Path, vertices_mm: np.ndarray, faces: np.ndarray, spacing_m: float | None = SPACING_M
) -> CastingModelAnalysis:
    path = folder / "model.stl"
    trimesh.Trimesh(vertices_mm, faces, process=False).export(path)
    return analyze_casting_model(StlReader().read(path, "mm").mesh, spacing_m)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("flipped", [[0], [17], [2, 9, 13, 20]], ids=str)
def test_flipped_triangles_do_not_change_volume_and_modulus(
    tmp_path: Path, shape: str, flipped: list[int]
) -> None:
    casting_mm, riser_mm, volume_m3 = SHAPES[shape]
    parts = [
        trimesh.creation.box(bounds=np.array(bounds, dtype=np.float64))
        for bounds in (casting_mm, riser_mm)
    ]
    vertices = np.vstack([part.vertices for part in parts])
    faces = np.vstack([parts[0].faces, parts[1].faces + len(parts[0].vertices)])
    clean = _analyze(tmp_path, vertices, faces)
    faces[flipped] = faces[flipped][:, ::-1]
    found = _analyze(tmp_path, vertices, faces)

    assert clean.modulus.volume_m3 == pytest.approx(volume_m3, rel=1e-9)
    assert found.modulus.volume_m3 == clean.modulus.volume_m3
    assert found.modulus.modulus_m == pytest.approx(clean.modulus.modulus_m, rel=1e-9)
    assert [w.message for w in found.warnings] == [w.message for w in clean.warnings]


@pytest.mark.parametrize("turned", [24, 30])
@pytest.mark.parametrize("spacing_m", [None, SPACING_M], ids=["automatic", "given"])
def test_a_block_with_half_of_its_triangles_turned_is_analyzed(
    turned: int, spacing_m: float | None
) -> None:
    # Its signed volume is zero or less, which stopped the grid generation. The mesh is built
    # here, not imported, so nothing repairs it; the parity rule fills a single body rightly.
    block = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [0.1, 0.06, 0.03]]).subdivide()
    faces = np.array(block.faces)
    faces[:turned] = faces[:turned, ::-1]
    mesh = SurfaceMesh.from_arrays(block.vertices, faces)
    assert mesh.volume_m3 < 1e-12
    casting = analyze_casting_model(mesh, spacing_m)
    assert casting.modulus.volume_m3 == pytest.approx(180e-6, rel=1e-9)
    assert casting.modulus.modulus_m == pytest.approx(180e-6 / 0.0216, rel=1e-6)
    assert casting.modulus.reference_volume_m3 is None
    # Both say that the volume was not checked: the one of the grid and the one of the modulus.
    quantities = [w.quantity for w in casting.warnings]
    assert SURFACE_ORIENTATION_QUANTITY in quantities
    assert MODULUS_REFERENCE_VOLUME_QUANTITY in quantities
    assert VOLUME_DEVIATION_QUANTITY not in quantities


@pytest.mark.parametrize("inner", ["cavity", "core", "body"])
def test_a_weak_majority_of_a_hollow_casting_is_not_repaired(tmp_path: Path, inner: str) -> None:
    # 55 % of the outer triangles face the wrong way: its direction would decide
    # whether the cavity is filled.
    def cube(low: float, high: float) -> trimesh.Trimesh:
        box: trimesh.Trimesh = trimesh.creation.box(bounds=[[low] * 3, [high] * 3])
        return box.subdivide().subdivide()

    parts = [cube(0.0, 120.0), cube(20.0, 100.0)]
    if inner != "body":
        parts[1].faces = parts[1].faces[:, ::-1]
    if inner == "core":
        parts.append(cube(40.0, 80.0))
    vertices = np.vstack([part.vertices for part in parts])
    faces = np.vstack([part.faces + k * len(parts[0].vertices) for k, part in enumerate(parts)])
    rows = np.random.default_rng(0).choice(192, 106, replace=False)
    faces[rows] = faces[rows][:, ::-1]
    path = tmp_path / "hollow.stl"
    trimesh.Trimesh(vertices, faces, process=False).export(path)
    read = StlReader().read(path, "mm")
    assert read.parameters["triangles_turned"] == 0
    assert [w.code for w in read.warnings] == [ImportWarningCode.INCONSISTENT_WINDING]


SPHERE = trimesh.creation.icosphere(subdivisions=3, radius=30.0)
SPLIT_BLOCK = trimesh.creation.box(extents=(100.0, 60.0, 30.0)).subdivide()
TILTED = trimesh.Trimesh(
    SPLIT_BLOCK.vertices @ Rotation.from_euler("xyz", [20, 35, 50], degrees=True).as_matrix().T,
    SPLIT_BLOCK.faces,
)


@pytest.mark.parametrize(
    ("solid_mm", "spacing_m"),
    [(SPHERE, 6e-3), (SPLIT_BLOCK, 2e-3), (SPLIT_BLOCK, None), (TILTED, 4e-3)],
    ids=["sphere", "block", "block-automatic", "tilted-block"],
)
def test_an_imported_solid_gives_the_values_of_the_clean_file(
    tmp_path: Path, solid_mm: trimesh.Trimesh, spacing_m: float | None
) -> None:
    clean = _analyze(tmp_path, solid_mm.vertices, solid_mm.faces, spacing_m)
    for turned in (1, 3, 10):
        faces = np.array(solid_mm.faces)
        rows = np.random.default_rng(0).choice(len(faces), turned, replace=False)
        faces[rows] = faces[rows][:, ::-1]
        found = _analyze(tmp_path, solid_mm.vertices, faces, spacing_m)
        assert found.modulus.volume_m3 == clean.modulus.volume_m3
        assert found.modulus.modulus_m == pytest.approx(clean.modulus.modulus_m, rel=1e-9)
        assert found.modulus.reference_volume_m3 == pytest.approx(
            clean.modulus.reference_volume_m3, rel=1e-9
        )
        assert [w.message for w in found.warnings] == [w.message for w in clean.warnings]


def test_a_web_between_two_flanges_gives_the_grid_of_the_clean_file(tmp_path: Path) -> None:
    # Two flanges 30 mm thick and a web 12 mm thick: one turned triangle hid the web.
    outline = [
        [0, 0], [100, 0], [100, 30], [56, 30], [56, 60], [100, 60],
        [100, 90], [0, 90], [0, 60], [44, 60], [44, 30], [0, 30],
    ]  # fmt: skip
    cap = [
        [11, 0, 1], [11, 1, 2], [11, 2, 3], [11, 3, 10], [10, 3, 4], [10, 4, 9],
        [8, 9, 4], [8, 4, 5], [8, 5, 6], [8, 6, 7],
    ]  # fmt: skip
    lower = np.column_stack([outline, np.zeros(12)])
    vertices = np.vstack([lower, lower + np.array([0.0, 0.0, 100.0])])
    here, after = np.arange(12), np.roll(np.arange(12), -1)
    faces = np.vstack(
        [
            np.array(cap)[:, ::-1],
            np.array(cap) + 12,
            np.column_stack([here, after, after + 12]),
            np.column_stack([here, after + 12, here + 12]),
        ]
    )
    clean = _analyze(tmp_path, vertices, faces, None)
    faces[0] = faces[0, ::-1]
    found = _analyze(tmp_path, vertices, faces, None)
    assert found.analysis.grid.spacing_m == clean.analysis.grid.spacing_m
    assert found.modulus.modulus_m == pytest.approx(clean.modulus.modulus_m, rel=1e-9)
    assert [w.message for w in found.warnings] == [w.message for w in clean.warnings]


def test_triangles_collapsed_to_an_edge_give_no_reference_volume() -> None:
    """The readers drop such triangles, but a mesh built in Python can have them.

    The mesh passes as closed and consistently oriented, but its shells have no known direction.
    """
    box = trimesh.creation.box(extents=(0.04, 0.04, 0.04))
    n = len(box.vertices)
    mesh = SurfaceMesh.from_arrays(
        np.vstack([box.vertices, [[0.0, 0.0, 0.0], [0.005, 0.0, 0.0], [0.0, 0.005, 0.0]]]),
        np.vstack([box.faces, [[n, n + 1, n + 1], [n + 2, n + 1, n + 1]]]),
        merge_vertices=False,
    )
    assert mesh.is_watertight
    assert mesh.to_trimesh().is_winding_consistent

    result = analyze_casting_model(mesh, 0.004)

    assert MODULUS_REFERENCE_VOLUME_QUANTITY in {w.quantity for w in result.warnings}
