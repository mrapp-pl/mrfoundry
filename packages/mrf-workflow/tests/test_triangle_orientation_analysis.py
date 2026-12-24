"""Volume and modulus of models with triangles that face the wrong way (issue #2520)."""

from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.workflow.distance_analysis import CastingModelAnalysis, analyze_casting_model

SPACING_M = 2e-3

# Fictitious blocks with a sunk riser: the shapes of the issue, in millimeters.
SHAPES = {
    "672-cm3": ([[0, 0, 0], [120, 80, 40]], [[30, 10, 0], [90, 70, 120]], 672e-6),
    "234-cm3": ([[0, 0, 0], [100, 60, 30]], [[35, 15, 10], [65, 45, 90]], 234e-6),
}


def _analyze(folder: Path, vertices_mm: np.ndarray, faces: np.ndarray) -> CastingModelAnalysis:
    path = folder / "model.stl"
    trimesh.Trimesh(vertices_mm, faces, process=False).export(path)
    return analyze_casting_model(StlReader().read(path, "mm").mesh, SPACING_M)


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
    (warning,) = casting.warnings
    assert "not consistently oriented" in warning.message
    assert "spacing" not in warning.message
