"""When the area of a mesh is not the surface area of the metal.

The models are invented blocks. The surface of the joined metal is calculated by hand.
"""

from collections.abc import Sequence

import numpy as np
import pytest

from mrfoundry.geometry import (
    ImportWarning,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
    t0,
    touching_faces,
)
from mrfoundry.geometry.surface_area import SurfaceAreaProblem, surface_area_problem

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

BLOCK: Box = ((0.0, 0.0, 0.0), (0.12, 0.08, 0.04))
ON_TOP: Box = ((0.03, 0.01, 0.04), (0.09, 0.07, 0.12))
FROM_THE_BOTTOM: Box = ((0.03, 0.01, 0.0), (0.09, 0.07, 0.12))
BESIDE: Box = ((0.125, 0.01, 0.0), (0.185, 0.07, 0.08))
BLOCK_M2 = 0.0352
"""2 * (0.12 * 0.08 + 0.12 * 0.04 + 0.08 * 0.04)"""
RISER_M2 = 0.0264
"""2 * 0.06 * 0.06 + 4 * 0.06 * 0.08"""


def _mesh(*boxes: Box, turned: slice = slice(0)) -> SurfaceMesh:
    """Boxes as separate shells of one mesh; the ``turned`` triangles face the wrong way."""
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    starts = np.cumsum([0, *(len(solid.vertices) for solid in solids)])
    faces = np.vstack([s.faces + at for s, at in zip(solids, starts, strict=False)])
    faces[turned] = faces[turned, ::-1]
    return SurfaceMesh.from_arrays(
        np.vstack([solid.vertices for solid in solids]), faces, merge_vertices=False
    )


def _problem(mesh: SurfaceMesh) -> SurfaceAreaProblem | None:
    return surface_area_problem(mesh, check_surface_mesh(mesh, source_unit="mm"))


@pytest.mark.parametrize(
    ("boxes", "area_m2"),
    [((BLOCK,), BLOCK_M2), ((BLOCK, BESIDE), BLOCK_M2 + RISER_M2)],
    ids=["one body", "bodies apart"],
)
def test_the_area_of_these_models_is_the_surface_of_the_metal(
    boxes: Sequence[Box], area_m2: float
) -> None:
    mesh = _mesh(*boxes)
    assert mesh.area_m2 == pytest.approx(area_m2)
    assert _problem(mesh) is None


def test_bodies_that_touch() -> None:
    mesh = _mesh(BLOCK, ON_TOP)
    # 616 cm2, and the joined metal has 544 cm2: two faces of 36 cm2 lie inside it.
    assert mesh.area_m2 == pytest.approx(BLOCK_M2 + RISER_M2)
    assert check_surface_mesh(mesh, source_unit="mm") == []
    assert _problem(mesh) is SurfaceAreaProblem.BODIES_TOUCH


def test_bodies_that_overlap() -> None:
    assert _problem(_mesh(BLOCK, FROM_THE_BOTTOM)) is SurfaceAreaProblem.BODIES_OVERLAP


def _warning(code: ImportWarningCode) -> ImportWarning:
    return ImportWarning(code, "invented")


def test_an_overlap_is_named_before_a_surface_that_runs_through_itself() -> None:
    mesh = _mesh(BLOCK)
    crossing = _warning(ImportWarningCode.SELF_CROSSING)
    overlap = _warning(ImportWarningCode.OVERLAPPING_SHELLS)
    assert surface_area_problem(mesh, [crossing]) is SurfaceAreaProblem.RUNS_THROUGH_ITSELF
    assert surface_area_problem(mesh, [crossing, overlap]) is SurfaceAreaProblem.BODIES_OVERLAP


@pytest.mark.parametrize("turned", [slice(6), slice(12)], ids=["half of it", "all of it"])
def test_a_block_with_wrong_normals(turned: slice) -> None:
    """Nothing can be looked for beside it, so only bodies clearly apart keep the area."""
    assert _problem(_mesh(BLOCK, turned=turned)) is None
    assert _problem(_mesh(BLOCK, BESIDE, turned=turned)) is None
    assert _problem(_mesh(BLOCK, ON_TOP, turned=turned)) is SurfaceAreaProblem.NOT_CHECKED


def test_an_open_surface_keeps_its_area() -> None:
    whole = _mesh(BLOCK, ON_TOP)
    mesh = SurfaceMesh.from_arrays(whole.vertices_m, whole.faces[1:], merge_vertices=False)
    assert not mesh.is_watertight
    assert _problem(mesh) is None


def test_a_search_that_stops_leaves_it_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(touching_faces, "_BASE_WORK_LIMIT", 0)
    monkeypatch.setattr(touching_faces, "_WORK_PER_TRIANGLE", 0)
    # The faces at 0.04 m lie in one plane and are apart.
    small: Box = ((0.13, 0.0, 0.04), (0.14, 0.01, 0.05))
    assert _problem(_mesh(BLOCK, small)) is SurfaceAreaProblem.NOT_CHECKED


def test_the_search_runs_once_for_a_mesh(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = _mesh(BLOCK, ON_TOP)
    first = _problem(mesh)

    def fail(_mesh: SurfaceMesh) -> None:
        raise AssertionError("searched again")

    monkeypatch.setattr("mrfoundry.geometry.surface_area.check_touching_faces", fail)
    assert _problem(mesh) is first is SurfaceAreaProblem.BODIES_TOUCH
