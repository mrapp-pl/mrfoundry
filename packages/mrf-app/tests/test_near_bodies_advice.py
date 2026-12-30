"""The advice about a gap between bodies when the cell limit refuses a fine enough grid (#3155).

A voxel spacing smaller than the gap keeps the bodies apart, but in a large model it can need more
cells than the limit. The Distance field panel and ``mrf analyze`` then must not advise it.
"""

import argparse
import io
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.cli_analysis import _print_analysis_notes
from mrfoundry.app.near_bodies_advice import (
    gap_spacing_exceeds_cell_limit,
    surely_keeps_bodies_apart,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid, layout_voxel_grid
from mrfoundry.mesh.errors import CellLimitError
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY, DEFAULT_ALIGNMENT, MAX_CELLS
from mrfoundry.mesh.near_bodies import (
    GAP_SPACING_NOT_POSSIBLE,
    NEAR_BODIES_QUANTITY,
    NearBodies,
    near_bodies_warning,
)
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.project import AnalysisWarning, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_FINER = {
    "en": "If the gaps are meant, give a voxel spacing smaller than the narrowest one: the grid "
    "then keeps the bodies apart.",
    "pl": "Jeśli szczeliny są zamierzone, podaj rozmiar woksela mniejszy niż najwęższa z nich: "
    "siatka rozdzieli wtedy bryły.",
}
_NO_SPACING = {
    "en": "If the gap is meant, no voxel spacing within the cell limit is sure to keep the bodies "
    "apart: close the gap, or accept that the grid joins the bodies.",
    "pl": "Jeśli szczelina jest zamierzona, żaden rozmiar woksela mieszczący się w limicie liczby "
    "komórek nie daje pewności, że siatka rozdzieli bryły: zlikwiduj szczelinę albo pogódź się z "
    "tym, że siatka połączy bryły.",
}
_CELL_LIMIT = {
    "en": "The cell limit does not allow a finer voxel spacing.",
    "pl": "Limit liczby komórek nie pozwala na mniejszy rozmiar woksela.",
}
_HINT = "hint: separate bodies nearly touch; if they belong together, close the gap and merge them "
_HINT_FINER_WITHOUT_SPACING = (
    "in CAD; otherwise give a voxel spacing smaller than the narrowest gap with --spacing-mm"
)
_HINT_FINER = f"{_HINT_FINER_WITHOUT_SPACING} (the thinnest wall does not change this)"
_HINT_NO_SPACING = (
    "in CAD; if the gap is meant, no voxel spacing within the cell limit is sure to keep the "
    "bodies apart: close the gap, or accept that the grid joins the bodies"
)

_SIDES = pytest.mark.parametrize(("gap_mm", "fits"), [(0.2, False), (2.0, True)])
"""The gap of the issue, whose spacing needs 425 million cells, and one ten times as wide."""


def _plate_with_risers_mm(gap_mm: float) -> trimesh.Trimesh:
    """The plate of the issue, 240 x 120 x 30 mm, with two round risers above it."""
    parts = [trimesh.creation.box(bounds=[(-120.0, -60.0, 0.0), (120.0, 60.0, 30.0)])]
    for x_mm in (-60.0, 60.0):
        riser = trimesh.creation.cylinder(radius=25.0, height=70.0, sections=64)
        riser.apply_translation((x_mm, 0.0, 30.0 + gap_mm + 35.0))
        parts.append(riser)
    joined = trimesh.util.concatenate(parts)
    assert isinstance(joined, trimesh.Trimesh)
    return joined


@pytest.fixture(params=["en", "pl"])
def language(request: pytest.FixtureRequest, qapp: "QApplication") -> Iterator[str]:
    """The language of the panel, with its translation installed."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    name = str(request.param)
    if name == "en":
        yield name
        return
    translator = QTranslator()
    assert translator.load(str(translation_binary(name)))
    qapp.installTranslator(translator)
    yield name
    qapp.removeTranslator(translator)


@pytest.mark.gui
@_SIDES
def test_the_panel_advises_only_a_spacing_within_the_cell_limit(
    language: str, gap_mm: float, fits: bool
) -> None:
    import dataclasses

    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.workflow import analyze_casting_model

    solid = _plate_with_risers_mm(gap_mm)
    mesh = SurfaceMesh.from_arrays(solid.vertices / 1000.0, solid.faces, merge_vertices=False)
    shown = ShownAnalysis.from_model_analysis(analyze_casting_model(mesh, 0.004))
    (warning,) = [w for w in shown.warnings if w.quantity == NEAR_BODIES_QUANTITY]
    panel = FieldPanel()
    panel.set_result(shown)
    right, wrong = (_FINER, _NO_SPACING) if fits else (_NO_SPACING, _FINER)
    assert panel.warning_message(warning).endswith(f" {right[language]}")
    assert wrong[language] not in panel.warning_message(warning)
    # The cell limit set the spacing of the analysis itself.
    limit = AnalysisWarning(code="low_confidence", message="x", quantity=CELL_LIMIT_QUANTITY)
    panel.set_result(dataclasses.replace(shown, warnings=(*shown.warnings, limit)))
    at_limit = _CELL_LIMIT if fits else _NO_SPACING
    assert panel.warning_message(warning).endswith(f" {at_limit[language]}")


@pytest.mark.parametrize("command", ["analyze", "run"])
@_SIDES
def test_the_hint_advises_only_a_spacing_within_the_cell_limit(
    command: str, gap_mm: float, fits: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hint and the ``warning:`` line above it, which is the message of ``mrf-mesh``."""
    stl, project = tmp_path / "plate.stl", tmp_path / "plate.mrcast"
    _plate_with_risers_mm(gap_mm).export(stl, file_type="stl")
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(project)]) == cli.EXIT_OK
    capsys.readouterr()

    assert cli.main([command, str(project), "--spacing-mm", "4", "--no-field"]) == cli.EXIT_OK
    lines = capsys.readouterr().err.splitlines()
    hint = lines[-1]
    (warning,) = [line for line in lines if "nearly touch, 2 pairs" in line]
    assert ("voxel edges smaller than the narrowest one" in warning) is fits
    assert (GAP_SPACING_NOT_POSSIBLE in warning) is not fits
    assert hint == _HINT + (_HINT_FINER if fits else _HINT_NO_SPACING)


def test_the_hint_rules_the_thinnest_wall_out_only_next_to_a_given_spacing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #3236: without ``--spacing-mm`` the thinnest wall sets the spacing of the grid."""
    stl, project = tmp_path / "plate.stl", tmp_path / "plate.mrcast"
    _plate_with_risers_mm(2.0).export(stl, file_type="stl")
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(project)]) == cli.EXIT_OK

    # A thinner wall keeps the bodies apart that a thicker one joins.
    for wall_mm, counts in (("30", "2 joined by the grid, 0"), ("6", "0 joined by the grid, 2")):
        capsys.readouterr()
        given = ["--thinnest-wall-mm", wall_mm, "--no-field"]
        assert cli.main(["analyze", str(project), *given]) == cli.EXIT_OK
        assert f"nearly touch, 2 pairs ({counts} kept apart)" in capsys.readouterr().err

    assert cli.main(["analyze", str(project), "--spacing-mm", "4", "--no-field"]) == cli.EXIT_OK
    assert capsys.readouterr().err.splitlines()[-1] == _HINT + _HINT_FINER
    # The same record, printed as if the program had chosen the spacing.
    record = load_project(project).project.analyses[-1]
    err = io.StringIO()
    _print_analysis_notes(record, err, argparse.Namespace(spacing_mm=None))
    assert err.getvalue().splitlines()[-1] == _HINT + _HINT_FINER_WITHOUT_SPACING


def _message(*gaps_m: float) -> str:
    pairs = tuple(NearBodies((0, i), 1, (0.0, 0.0, 0.0), gap) for i, gap in enumerate(gaps_m, 1))
    warning = near_bodies_warning(pairs, (0.004, 0.004, 0.004))
    assert warning is not None
    return warning.message


def _grid_of(bounds_m: np.ndarray, spacing_m: float) -> VoxelGrid:
    layout = layout_voxel_grid(bounds_m, spacing_m, DEFAULT_ALIGNMENT)
    return VoxelGrid.from_layout(layout, np.ones(layout.shape, dtype=bool))


@pytest.mark.parametrize(("gap_m", "cells", "exceeds"), [(221e-6, 460, False), (219e-6, 464, True)])
def test_the_count_is_that_of_the_grid_with_its_margin(
    gap_m: float, cells: int, exceeds: bool
) -> None:
    """Of a cube, the cells of the model alone fit in both cases, those with the margin in one."""
    bounds_m = np.array([[0.02, -0.03, 0.0], [0.12, 0.07, 0.1]])
    layout = layout_voxel_grid(bounds_m, 0.985 * gap_m, DEFAULT_ALIGNMENT)
    assert layout.shape == (cells + 2,) * 3
    assert cells**3 <= MAX_CELLS
    assert (layout.cell_count > MAX_CELLS) is exceeds
    grid = _grid_of(bounds_m, 0.004)
    assert gap_spacing_exceeds_cell_limit(_message(gap_m), grid) is exceeds


def test_a_spacing_that_is_advised_is_not_refused() -> None:
    """The generator accepts or refuses the spacing just below the gap as the advice says."""
    box = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (1.0, 0.002, 0.002)])
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    grid = generate_voxel_grid(mesh, 0.001).grid
    refused = 0.00002
    assert gap_spacing_exceeds_cell_limit(_message(refused), grid)
    with pytest.raises(CellLimitError):
        generate_voxel_grid(mesh, 0.985 * refused)
    accepted = 0.0002
    assert not gap_spacing_exceeds_cell_limit(_message(accepted), grid)
    assert generate_voxel_grid(mesh, 0.985 * accepted).grid.cell_count <= MAX_CELLS


@pytest.mark.parametrize(("padding_voxels", "exceeds"), [(1, False), (10, True)])
def test_the_margin_is_that_of_the_grid(padding_voxels: int, exceeds: bool) -> None:
    bounds_m = np.array([[0.0, 0.0, 0.0], [0.1, 0.1, 0.1]])
    layout = layout_voxel_grid(bounds_m, 0.004, DEFAULT_ALIGNMENT, padding_voxels=padding_voxels)
    grid = VoxelGrid.from_layout(layout, np.ones(layout.shape, dtype=bool))
    assert gap_spacing_exceeds_cell_limit(_message(222e-6), grid) is exceeds


def test_the_narrowest_of_the_gaps_decides() -> None:
    grid = _grid_of(np.array([[0.0, 0.0, 0.0], [0.24, 0.12, 0.1]]), 0.004)
    assert not gap_spacing_exceeds_cell_limit(_message(0.002, 0.003), grid)
    assert gap_spacing_exceeds_cell_limit(_message(0.002, 0.0002), grid)


@pytest.mark.parametrize(
    ("message", "exceeds"),
    [
        ("another text", False),
        # A warning of an earlier version, about bodies that the grid joins.
        (
            "the voxel grid joins separate bodies of the casting model (1 pair): 0.2 mm apart, "
            "joined at (12.5, -30, 0) mm; the analyses take such bodies for one casting",
            True,
        ),
        # Too narrow to count the cells.
        (_message(1e-12), True),
    ],
)
def test_other_messages(message: str, exceeds: bool) -> None:
    grid = _grid_of(np.array([[0.0, 0.0, 0.0], [0.24, 0.12, 0.1]]), 0.004)
    assert gap_spacing_exceeds_cell_limit(message, grid) is exceeds


@pytest.mark.parametrize(
    ("spacing_m", "gaps_m", "apart"),
    [
        (0.00196, (0.002,), True),
        (0.00198, (0.002,), False),  # the true gap can be a little narrower than the number
        (0.00196, (0.003, 0.002), True),
        (0.0025, (0.003, 0.002), False),
        (0.001, (0.0,), False),
    ],
)
def test_only_a_spacing_below_the_narrowest_gap_surely_keeps_bodies_apart(
    spacing_m: float, gaps_m: tuple[float, ...], apart: bool
) -> None:
    assert surely_keeps_bodies_apart(spacing_m, _message(*gaps_m)) is apart


def test_without_a_known_gap_no_spacing_surely_keeps_bodies_apart() -> None:
    assert not surely_keeps_bodies_apart(1e-6, "another text")
