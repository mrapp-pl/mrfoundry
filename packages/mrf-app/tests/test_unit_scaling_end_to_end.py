"""End-to-end check of import units and model scale (PLAN section 5, Tests).

PLAN section 5 says "scaling x k gives modulus x k". The same block is written as an STL in
m, mm, cm and in, imported with the matching ``--unit`` and analyzed with ``mrf analyze
--spacing-mm`` set to the same SI length. The SI numbers stored in ``project.json`` (volume,
cooling area, modulus, maximum distance) must agree. A second case scales the model and the
voxel spacing by k: modulus x k, volume x k^3 and area x k^2.

Only the import, the units and an explicit spacing are covered here. The grid itself is the
business of ``mrf-mesh``.

STEP is not covered: ``write_step`` always writes millimeters (``mrfoundry.cad.step_io``), so a
STEP file in inches cannot be produced with it.

Tolerance. STL stores float32 coordinates (relative rounding 6e-8). A vertex in inches, e.g.
4.7244..., is rounded to float32 before the import converts it to meters, so the meter
coordinates of the same block differ between units by about 1e-7 relative. That can only
change the voxelization when a face lies within that distance of a voxel center, which is not
the case for this block (120 x 80 x 40 mm, 4 mm spacing = 30 x 20 x 10 = 6000 voxels: the faces
lie on voxel faces, so a voxel flip would change the volume by at least 1 / 6000 = 1.7e-4).
The area comes from the surface mesh and carries the float32 error of the vertices directly.
``FLOAT32_RTOL`` (1e-5) is about 100 times the float32 rounding and about 1/17 of the smallest
voxel flip. The stored spacing is not exactly 4 mm either: the grid fits the (float32-rounded)
model extent, which shifts it by up to about 5e-8 relative (seen: 0.0040000001 m for inches).
"""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.core.units import LengthUnit
from mrfoundry.project import load_project

BLOCK_M = np.array([0.12, 0.08, 0.04])
SPACING_MM = 4.0
METERS_PER_UNIT: dict[LengthUnit, float] = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254}
"""Written out here on purpose (the inch is exactly 25.4 mm by definition): the test must not
use the unit map of the code under test, or a wrong factor there would cancel out."""
CLI_TIMEOUT_S = 120
FLOAT32_RTOL = 1e-5
"""See the module docstring: about 100 x the float32 rounding, below one voxel flip."""


@dataclass(frozen=True)
class _Numbers:
    volume_m3: float
    area_m2: float
    modulus_m: float
    max_distance_m: float
    spacing_m: tuple[float, float, float]


def _mrf(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mrfoundry.app.cli", *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )


def _block_stl(path: Path, unit: LengthUnit, scale: float) -> Path:
    """Write the block, scaled by ``scale``, with its coordinates in ``unit``."""
    block = trimesh.creation.box(extents=BLOCK_M * scale)
    vertices = (np.asarray(block.vertices) + BLOCK_M * scale / 2) / METERS_PER_UNIT[unit]
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return path


def _import_and_analyze(tmp_path: Path, unit: LengthUnit, scale: float = 1.0) -> _Numbers:
    model = _block_stl(tmp_path / f"block_{unit}.stl", unit, scale)
    project = tmp_path / f"block_{unit}.mrcast"
    imported = _mrf("import", model, "--unit", unit, "-o", project)
    assert imported.returncode == 0, imported.stderr
    spacing_mm = repr(SPACING_MM * scale)
    analyzed = _mrf("analyze", project, "--spacing-mm", spacing_mm, "--no-field")
    assert analyzed.returncode == 0, analyzed.stderr
    record = load_project(project).project.analyses[0]
    modulus = record.modulus
    assert modulus is not None
    assert modulus.modulus_m is not None
    return _Numbers(
        volume_m3=modulus.volume_m3,
        area_m2=modulus.cooling_area_m2,
        modulus_m=modulus.modulus_m,
        max_distance_m=record.max_distance_m,
        spacing_m=record.spacing_m,
    )


@pytest.fixture(scope="module")
def reference(tmp_path_factory: pytest.TempPathFactory) -> _Numbers:
    return _import_and_analyze(tmp_path_factory.mktemp("reference_m"), "m")


def test_reference_numbers_are_the_block(reference: _Numbers) -> None:
    area_m2 = 2 * (0.12 * 0.08 + 0.12 * 0.04 + 0.08 * 0.04)
    assert reference.spacing_m == pytest.approx((0.004,) * 3, rel=FLOAT32_RTOL)
    assert reference.volume_m3 == pytest.approx(0.12 * 0.08 * 0.04, rel=FLOAT32_RTOL)
    assert reference.area_m2 == pytest.approx(area_m2, rel=FLOAT32_RTOL)
    assert reference.modulus_m == pytest.approx(reference.volume_m3 / reference.area_m2, rel=1e-9)


@pytest.mark.parametrize("unit", ["mm", "cm", "in"])
def test_same_block_in_another_unit_gives_the_same_si_numbers(
    tmp_path: Path, reference: _Numbers, unit: LengthUnit
) -> None:
    got = _import_and_analyze(tmp_path, unit)

    assert got.spacing_m == pytest.approx(reference.spacing_m, rel=FLOAT32_RTOL)
    assert got.volume_m3 == pytest.approx(reference.volume_m3, rel=FLOAT32_RTOL)
    assert got.area_m2 == pytest.approx(reference.area_m2, rel=FLOAT32_RTOL)
    assert got.modulus_m == pytest.approx(reference.modulus_m, rel=FLOAT32_RTOL)
    assert got.max_distance_m == pytest.approx(reference.max_distance_m, rel=FLOAT32_RTOL)


@pytest.mark.slow
@pytest.mark.parametrize(("unit", "k"), [("mm", 2.0), ("cm", 2.5), ("in", 0.5)])
def test_model_and_spacing_scaled_by_k_scale_the_numbers(
    tmp_path: Path, reference: _Numbers, unit: LengthUnit, k: float
) -> None:
    got = _import_and_analyze(tmp_path, unit, k)

    assert got.modulus_m == pytest.approx(k * reference.modulus_m, rel=FLOAT32_RTOL)
    assert got.volume_m3 == pytest.approx(k**3 * reference.volume_m3, rel=FLOAT32_RTOL)
    assert got.area_m2 == pytest.approx(k**2 * reference.area_m2, rel=FLOAT32_RTOL)
    assert got.max_distance_m == pytest.approx(k * reference.max_distance_m, rel=FLOAT32_RTOL)
