"""The warnings in the provenance of every analysis come from one shared helper (#862).

The provenance of the distance field, modulus, hot spot, hot spot convergence and feeding
analyses records each warning as a dict of its code, quantity, value and message, in that
order. Each module used to carry its own copy of the helper that builds the dict; they now
share :func:`mrfoundry.analysis._provenance.warning_provenance`. The records must not
change, so the tests below put known warnings into results computed on the dumbbell of
``tests/test_hot_spots.py`` and on a cube, and compare the serialized provenance with the
records written out by hand, byte for byte.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import math
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.analysis import (
    distance_analysis,
    feeding,
    hot_spot_convergence,
    hot_spots,
    modulus,
)
from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.convergence import ConvergenceStudy
from mrfoundry.analysis.distance_analysis import DistanceAnalysis
from mrfoundry.analysis.feeding import FeedingAnalysis, feeding_routes
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence
from mrfoundry.analysis.hot_spots import HotSpotAnalysis
from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

H = 0.01
"""Coarse grid spacing of the tests, in meters; the fine grid has h/2."""

MODULES = (distance_analysis, feeding, hot_spot_convergence, hot_spots, modulus)
"""The modules whose provenance records warnings."""

PACKAGE_DIR = Path(distance_analysis.__file__).parent
"""The source directory of ``mrfoundry.analysis``."""

RECORD_KEYS = frozenset({"code", "quantity", "value", "message"})
"""The keys of a warning record in a provenance."""

WARNINGS = (
    RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity="fictitious_length_m",
        value=0.25,
        valid_range=ValidityRange(min=0.0, max=0.1, unit="m"),
        message="fictitious_length_m = 0.25 m is outside the validity range [0.0, 0.1] m",
    ),
    RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity="fictitious_count",
        message="fictitious_count rests on a default value",
    ),
    RuleWarning(
        code=WarningCode.NON_FINITE,
        quantity="fictitious_ratio",
        value=math.inf,
        valid_range=ValidityRange(min=0.0, max=1.0, unit="1"),
        message="fictitious_ratio = inf is not a finite number",
    ),
    RuleWarning(
        code=WarningCode.NON_FINITE,
        quantity="fictitious_time_s",
        value=math.nan,
        message="fictitious_time_s = nan s is not a finite number",
    ),
)
"""Fictitious warnings: a value in a range, no value, an infinite value and NaN."""

EXPECTED_RECORDS: list[dict[str, Any]] = [
    {
        "code": "out_of_range",
        "quantity": "fictitious_length_m",
        "value": 0.25,
        "message": "fictitious_length_m = 0.25 m is outside the validity range [0.0, 0.1] m",
    },
    {
        "code": "low_confidence",
        "quantity": "fictitious_count",
        "value": None,
        "message": "fictitious_count rests on a default value",
    },
    {
        "code": "non_finite",
        "quantity": "fictitious_ratio",
        "value": math.inf,
        "message": "fictitious_ratio = inf is not a finite number",
    },
    {
        "code": "non_finite",
        "quantity": "fictitious_time_s",
        "value": math.nan,
        "message": "fictitious_time_s = nan s is not a finite number",
    },
]
"""The records of :data:`WARNINGS` as the provenance wrote them before #862: the valid
range is not recorded."""

EXPECTED_JSON = (
    '[{"code": "out_of_range", "quantity": "fictitious_length_m", "value": 0.25, '
    '"message": "fictitious_length_m = 0.25 m is outside the validity range [0.0, 0.1] m"}, '
    '{"code": "low_confidence", "quantity": "fictitious_count", "value": null, '
    '"message": "fictitious_count rests on a default value"}, '
    '{"code": "non_finite", "quantity": "fictitious_ratio", "value": Infinity, '
    '"message": "fictitious_ratio = inf is not a finite number"}, '
    '{"code": "non_finite", "quantity": "fictitious_time_s", "value": NaN, '
    '"message": "fictitious_time_s = nan s is not a finite number"}]'
)
"""``json.dumps`` of :data:`EXPECTED_RECORDS`, written out: the bytes every provenance
writes for :data:`WARNINGS`."""


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


# Two cubes (100 mm and 60 mm) joined by a 20 mm x 20 mm bar, as in test_hot_spots.py: two
# hot spots and one neck.
DUMBBELL = _boxes(
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)


def _assert_records(records: object) -> None:
    """``records`` are the records of :data:`WARNINGS`, the same bytes in JSON."""
    assert isinstance(records, list)
    assert [list(record) for record in records] == [list(r) for r in EXPECTED_RECORDS]
    assert json.dumps(records) == json.dumps(EXPECTED_RECORDS) == EXPECTED_JSON


def _with_warnings_analysis(analysis: DistanceAnalysis) -> DistanceAnalysis:
    return dataclasses.replace(analysis, warnings=WARNINGS)


def _with_warnings_hot_spots(analysis: HotSpotAnalysis) -> HotSpotAnalysis:
    spots = tuple(dataclasses.replace(spot, warnings=WARNINGS) for spot in analysis.hot_spots)
    return dataclasses.replace(analysis, hot_spots=spots, warnings=WARNINGS)


@pytest.fixture(scope="module")
def convergence() -> HotSpotConvergence:
    """The hot spot convergence of the dumbbell, every part with :data:`WARNINGS`."""
    result = hot_spot_convergence.hot_spot_convergence(DUMBBELL, H)
    study = result.study
    study = ConvergenceStudy(
        requested_spacing_m=study.requested_spacing_m,
        coarse=_with_warnings_analysis(study.coarse),
        fine=_with_warnings_analysis(study.fine),
        max_distance=study.max_distance,
        volume=study.volume,
    )
    comparison = dataclasses.replace(
        result.comparison,
        coarse=_with_warnings_hot_spots(result.coarse),
        fine=_with_warnings_hot_spots(result.fine),
        warnings=WARNINGS,
    )
    return dataclasses.replace(result, study=study, comparison=comparison)


def test_the_provenance_of_the_distance_analysis_keeps_its_warning_records(
    convergence: HotSpotConvergence,
) -> None:
    for analysis in (convergence.study.coarse, convergence.study.fine):
        _assert_records(analysis.to_provenance()["analysis"]["warnings"])
    provenance = convergence.to_provenance()["study"]
    for grid in ("coarse", "fine"):
        _assert_records(provenance[grid]["analysis"]["warnings"])


def test_the_provenance_of_the_hot_spots_keeps_its_warning_records(
    convergence: HotSpotConvergence,
) -> None:
    for analysis in (convergence.coarse, convergence.fine):
        assert analysis.hot_spots
        provenance = analysis.to_provenance()
        _assert_records(provenance["warnings"])
        for spot, record in zip(analysis.hot_spots, provenance["hot_spots"], strict=True):
            _assert_records(record["warnings"])
            _assert_records(spot.to_provenance()["warnings"])


def test_the_provenance_of_the_hot_spot_convergence_keeps_its_warning_records(
    convergence: HotSpotConvergence,
) -> None:
    _assert_records(convergence.comparison.to_provenance()["warnings"])
    provenance = convergence.to_provenance()
    _assert_records(provenance["comparison"]["warnings"])
    for grid in ("coarse", "fine"):
        _assert_records(provenance["hot_spots"][grid]["warnings"])


def test_the_provenance_of_the_feeding_routes_keeps_its_warning_records(
    convergence: HotSpotConvergence,
) -> None:
    result = feeding_routes(convergence.coarse, [1])
    assert result.routes
    routes = tuple(dataclasses.replace(route, warnings=WARNINGS) for route in result.routes)
    analysis: FeedingAnalysis = dataclasses.replace(result, routes=routes, warnings=WARNINGS)
    provenance = analysis.to_provenance()
    _assert_records(provenance["warnings"])
    for route, record in zip(routes, provenance["routes"], strict=True):
        _assert_records(record["warnings"])
        _assert_records(route.to_provenance()["warnings"])


def test_the_provenance_of_the_modulus_keeps_its_warning_records() -> None:
    solid = t0.cube(0.1)
    grid = generate_voxel_grid(solid.mesh, H).grid
    result = casting_modulus(grid, solid.mesh.triangles_m, reference_volume_m3=solid.volume_m3)
    _assert_records(dataclasses.replace(result, warnings=WARNINGS).to_provenance()["warnings"])


def test_the_shared_helper_writes_the_records() -> None:
    _assert_records([warning_provenance(warning) for warning in WARNINGS])


@pytest.mark.parametrize("module", MODULES, ids=lambda module: module.__name__)
def test_no_module_keeps_its_own_copy_of_the_helper(module: Any) -> None:
    """Every module builds the records with the shared helper, none with a copy of it."""
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    functions = [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    assert "_warning_to_dict" not in functions
    assert "warning_provenance" in vars(module)


def _record_literals(path: Path) -> list[int]:
    """Return the lines of the dict literals in ``path`` that hold every key of a record."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = {key.value for key in node.keys if isinstance(key, ast.Constant)}
            if keys >= RECORD_KEYS:
                lines.append(node.lineno)
    return lines


def test_only_the_shared_helper_writes_a_warning_record() -> None:
    """No module of the package builds a record itself, under any name or inline."""
    literals = {
        path.name: lines
        for path in sorted(PACKAGE_DIR.glob("*.py"))
        if path.name != "_provenance.py" and (lines := _record_literals(path))
    }
    assert literals == {}
    assert _record_literals(PACKAGE_DIR / "_provenance.py")
