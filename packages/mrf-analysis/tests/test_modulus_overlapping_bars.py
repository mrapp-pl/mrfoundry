"""The modulus of overlapping bars that share a corner edge, read from an STL file (issue #2826)."""

from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.geometry import ImportWarningCode
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.mesh import generate_voxel_grid

Bounds = tuple[tuple[float, float, float], tuple[float, float, float]]

RING: list[Bounds] = [
    ((0, 0, 0), (150, 30, 30)),
    ((120, 0, 0), (150, 150, 30)),
    ((0, 120, 0), (150, 150, 30)),
    ((0, 0, 0), (30, 150, 30)),
]
L_SHAPE: list[Bounds] = [((0, 0, 0), (100, 30, 30)), ((70, 0, 0), (100, 100, 30))]


@pytest.mark.parametrize(
    ("bars", "spacing_m", "volume_m3", "area_m2"),
    # By hand, for the union of the bars.
    [(RING, 3e-3, 432e-6, 576e-4), (L_SHAPE, 2e-3, 153e-6, 222e-4)],
    ids=["ring", "L"],
)
def test_the_union_of_the_bars_is_analyzed(
    tmp_path: Path, bars: list[Bounds], spacing_m: float, volume_m3: float, area_m2: float
) -> None:
    path = tmp_path / "bars.stl"
    boxes = [trimesh.creation.box(bounds=bounds) for bounds in bars]
    vertices = np.vstack([box.vertices for box in boxes])
    faces = np.vstack([box.faces + 8 * k for k, box in enumerate(boxes)])
    trimesh.Trimesh(vertices, faces, process=False).export(path)

    model = StlReader().read(path, "mm")
    result = casting_modulus(generate_voxel_grid(model.mesh, spacing_m).grid, model.mesh)

    assert [warning.code for warning in model.warnings] == [ImportWarningCode.OVERLAPPING_SHELLS]
    assert result.volume_m3 == pytest.approx(volume_m3, rel=2e-3)
    assert result.cooling_area_m2 == pytest.approx(area_m2, rel=2e-3)
    assert result.modulus_m == pytest.approx(volume_m3 / area_m2, rel=3e-3)
