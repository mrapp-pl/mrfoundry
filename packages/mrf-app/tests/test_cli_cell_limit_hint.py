"""The hint of ``mrf analyze`` when the automatic voxel spacing fails at the cell limit (#2656)."""

from pathlib import Path

import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.app import cli


def test_without_a_spacing_the_cell_limit_error_asks_for_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A fictitious needle, 1 m long and 1 um thick, oblique to the grid: at the finest spacing
    # that the cell limit allows (about 1 mm), no voxel center lies in it.
    needle = trimesh.creation.box(extents=(1.0, 1e-6, 1e-6))
    turned = Rotation.from_euler("ZY", [40.0, -29.0], degrees=True)
    needle.vertices = turned.apply(needle.vertices)
    stl, project = tmp_path / "needle.stl", tmp_path / "needle.mrcast"
    needle.export(stl, file_type="stl")
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    capsys.readouterr()

    assert cli.main(["analyze", str(project)]) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines()[-1] == (
        "error: no voxel center lies inside the solid even at the finest spacing allowed by the "
        "cell limit; try giving the voxel spacing with --spacing-mm"
    )
