"""The figures of a generated voxel grid without words, and the lines ``mrf mesh`` makes of them.

The grids come from the T0 plate (20 mm wall, 100 mm square). Cases that a small model does not
give are made by replacing fields of a generated grid.
"""

import dataclasses
import subprocess
import sys

import numpy as np
import pytest

from mrfoundry.app import cli_mesh
from mrfoundry.app.cli_mesh import mesh_rows
from mrfoundry.app.mesh_figures import (
    MeshFigure,
    MeshQuantity,
    MeshState,
    MeshValue,
    mesh_figures,
)
from mrfoundry.core.units import mm_to_m
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_QUANTITY
from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL, WallSource
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY

_Q = MeshQuantity
_SOLID = t0.plate(mm_to_m(20.0), mm_to_m(100.0), mm_to_m(100.0)).mesh


@pytest.fixture(scope="module")
def given_wall() -> GeneratedVoxelGrid:
    return generate_voxel_grid(_SOLID, thinnest_wall_m=mm_to_m(20.0), locate_quality=True)


@pytest.fixture(scope="module")
def estimated() -> GeneratedVoxelGrid:
    return generate_voxel_grid(_SOLID, locate_quality=True)


@pytest.fixture(scope="module")
def given_spacing() -> GeneratedVoxelGrid:
    return generate_voxel_grid(_SOLID, mm_to_m(15.0), locate_quality=True)


def _figures(
    generated: GeneratedVoxelGrid, decimal_point: str = "."
) -> dict[MeshQuantity, MeshFigure]:
    figures = mesh_figures(generated, import_warnings=0, decimal_point=decimal_point)
    assert [figure.quantity for figure in figures] == list(MeshQuantity)
    return {figure.quantity: figure for figure in figures}


def _lines(generated: GeneratedVoxelGrid) -> dict[str, str]:
    return dict(row.split(": ", 1) for row in mesh_rows(generated, import_warnings=0))


def _counts(*counts: int) -> tuple[MeshValue, ...]:
    return tuple(MeshValue(str(count)) for count in counts)


def test_figures_of_a_given_wall(given_wall: GeneratedVoxelGrid) -> None:
    located = given_wall.located_fill_check
    assert located is not None
    samples = int(located.samples.sum())
    zero_percent = (MeshValue("0", "%"),)
    # 5 mm voxels (20 mm / 4) on 100 x 100 x 20 mm plus one empty layer per side.
    assert mesh_figures(given_wall, import_warnings=2) == (
        MeshFigure(_Q.SPACING, (MeshValue("5", "mm"),) * 3),
        MeshFigure(_Q.REQUESTED_SPACING, (MeshValue("5", "mm"),), MeshState.FROM_THINNEST_WALL),
        MeshFigure(_Q.GRID_SHAPE, _counts(22, 22, 6)),
        MeshFigure(_Q.CELL_COUNT, _counts(2904)),
        MeshFigure(_Q.INSIDE_COUNT, _counts(1600)),
        MeshFigure(
            _Q.PEAK_MEMORY,
            (MeshValue("0.119", "MB"), MeshValue(str(PEAK_BYTES_PER_CELL), "B")),
        ),
        MeshFigure(_Q.THINNEST_WALL, (MeshValue("20", "mm"),), MeshState.GIVEN),
        MeshFigure(_Q.VOXELS_ACROSS_THINNEST_WALL, _counts(4), limit=MeshValue("4")),
        MeshFigure(_Q.VOXEL_VOLUME, (MeshValue("200", "cm3"),)),
        MeshFigure(_Q.MODEL_VOLUME, (MeshValue("200", "cm3"),)),
        MeshFigure(_Q.VOLUME_DEVIATION, (MeshValue("+0.0", "%"),)),
        MeshFigure(_Q.UNRESOLVED_SURFACE, zero_percent),
        MeshFigure(_Q.UNRESOLVED_GAP, zero_percent),
        MeshFigure(_Q.THIN_SECTION, (), MeshState.NOT_MEASURED),
        MeshFigure(_Q.LOCATED_UNRESOLVED_SURFACE, _counts(0, samples, 0)),
        MeshFigure(_Q.LOCATED_UNRESOLVED_GAP, _counts(0, samples, 0)),
        MeshFigure(_Q.LOCATED_THIN_SECTION, (), MeshState.NOT_MEASURED),
        MeshFigure(_Q.ESTIMATE_PASSES, (), MeshState.THINNEST_WALL_GIVEN),
        MeshFigure(_Q.WARNINGS, _counts(2)),
    )


def test_figures_of_an_estimated_wall(estimated: GeneratedVoxelGrid) -> None:
    generated = dataclasses.replace(
        estimated, thinnest_wall_m=mm_to_m(38.3), thinnest_wall_uncertainty_m=mm_to_m(2.4)
    )
    figures = _figures(generated)
    assert figures[_Q.THINNEST_WALL] == MeshFigure(
        _Q.THINNEST_WALL, (MeshValue("38.3", "mm"), MeshValue("2.4", "mm")), MeshState.ESTIMATED
    )
    assert figures[_Q.REQUESTED_SPACING].state is MeshState.FROM_THINNEST_WALL
    passes = len(generated.estimate_passes)
    assert passes > 0
    assert figures[_Q.ESTIMATE_PASSES] == MeshFigure(
        _Q.ESTIMATE_PASSES, _counts(passes), MeshState.SETTLED
    )
    thin = figures[_Q.THIN_SECTION]
    assert (thin.values, thin.state) == ((MeshValue("0", "%"),), None)
    assert thin.limit is not None
    assert thin.limit.unit == "mm"
    lines = _lines(generated)
    assert lines["thinnest wall"] == "38.3 mm ± 2.4 mm (estimated)"
    assert lines["automatic-spacing passes"] == f"{passes}, estimate settled"
    assert lines[f"surface on too thin sections (below {thin.limit.text} mm)"] == "0 %"


def test_an_estimate_without_an_uncertainty_that_did_not_settle(
    estimated: GeneratedVoxelGrid,
) -> None:
    generated = dataclasses.replace(
        estimated,
        thinnest_wall_m=mm_to_m(20.0),
        thinnest_wall_uncertainty_m=None,
        estimate_stable=False,
    )
    figures = _figures(generated)
    assert figures[_Q.THINNEST_WALL] == MeshFigure(
        _Q.THINNEST_WALL, (MeshValue("20", "mm"),), MeshState.ESTIMATED
    )
    assert figures[_Q.ESTIMATE_PASSES].state is MeshState.NOT_SETTLED
    lines = _lines(generated)
    assert lines["thinnest wall"] == "20 mm (estimated)"
    assert lines["automatic-spacing passes"].endswith(", estimate NOT settled")


@pytest.mark.parametrize(
    ("source", "state", "line"),
    [
        (
            "estimated",
            MeshState.SOLID_NOT_RESOLVED,
            "not determined (part of the solid is not resolved)",
        ),
        (None, MeshState.NOT_FOUND, "not found"),
    ],
)
def test_a_wall_that_is_not_determined(
    given_spacing: GeneratedVoxelGrid, source: WallSource | None, state: MeshState, line: str
) -> None:
    generated = dataclasses.replace(
        given_spacing,
        thinnest_wall_m=None,
        thinnest_wall_source=source,
        thinnest_wall_uncertainty_m=None,
        voxels_across_thinnest_wall=None,
    )
    figures = _figures(generated)
    assert figures[_Q.THINNEST_WALL] == MeshFigure(_Q.THINNEST_WALL, (), state)
    assert figures[_Q.VOXELS_ACROSS_THINNEST_WALL] == MeshFigure(
        _Q.VOXELS_ACROSS_THINNEST_WALL, (), MeshState.NOT_DETERMINED, MeshValue("4")
    )
    lines = _lines(generated)
    assert lines["thinnest wall"] == line
    assert lines["voxels across the thinnest wall"] == "not determined (at least 4 needed)"


def test_a_wall_that_near_bodies_leave_undetermined(given_spacing: GeneratedVoxelGrid) -> None:
    near = RuleWarning(code=WarningCode.OUT_OF_RANGE, quantity=NEAR_BODIES_QUANTITY, message="x")
    lost = RuleWarning(
        code=WarningCode.OUT_OF_RANGE, quantity=UNRESOLVED_SURFACE_QUANTITY, message="x"
    )
    generated = dataclasses.replace(
        given_spacing,
        thinnest_wall_m=None,
        thinnest_wall_source="estimated",
        thinnest_wall_uncertainty_m=None,
        voxels_across_thinnest_wall=None,
        warnings=(near,),
    )
    assert _figures(generated)[_Q.THINNEST_WALL].state is MeshState.BODIES_NEARLY_TOUCH
    assert _lines(generated)["thinnest wall"] == "not determined (separate bodies nearly touch)"
    both = dataclasses.replace(generated, warnings=(near, lost))
    assert _figures(both)[_Q.THINNEST_WALL].state is MeshState.SOLID_NOT_RESOLVED


def test_figures_of_an_explicit_spacing(given_spacing: GeneratedVoxelGrid) -> None:
    figures = _figures(given_spacing)
    assert figures[_Q.REQUESTED_SPACING] == MeshFigure(
        _Q.REQUESTED_SPACING, (MeshValue("15", "mm"),), MeshState.GIVEN
    )
    assert figures[_Q.ESTIMATE_PASSES] == MeshFigure(
        _Q.ESTIMATE_PASSES, (), MeshState.SPACING_GIVEN
    )
    located = given_spacing.located_fill_check
    assert located is not None
    hits, samples = located.thin_section_hits, located.thin_section_samples
    flagged = located.thin_section
    assert hits is not None
    assert samples is not None
    assert flagged is not None
    # Three different numbers, so an exchange of two of them is seen.
    counts = (int(hits.sum()), int(samples.sum()), int(flagged.sum()))
    assert len(set(counts)) == 3
    assert figures[_Q.LOCATED_THIN_SECTION] == MeshFigure(_Q.LOCATED_THIN_SECTION, _counts(*counts))
    assert _lines(given_spacing)["located, too thin sections"] == (
        f"{counts[0]} of {counts[1]} samples, on {counts[2]} triangles"
    )


def test_a_count_flagged_as_too_few_never_reads_as_the_minimum(
    given_spacing: GeneratedVoxelGrid,
) -> None:
    generated = dataclasses.replace(given_spacing, voxels_across_thinnest_wall=3.996)
    assert any(w.quantity == "voxels_across_thinnest_wall" for w in generated.warnings)
    assert _figures(generated)[_Q.VOXELS_ACROSS_THINNEST_WALL].values == (MeshValue("3.996"),)
    passed = dataclasses.replace(generated, warnings=())
    assert _figures(passed)[_Q.VOXELS_ACROSS_THINNEST_WALL].values == (MeshValue("4"),)


def test_every_figure_shows_its_own_field(estimated: GeneratedVoxelGrid) -> None:
    """Every field has another value, so a figure that takes a wrong one is seen."""
    fill, located = estimated.fill_check, estimated.located_fill_check
    assert fill is not None
    assert located is not None
    generated = dataclasses.replace(
        estimated,
        grid=dataclasses.replace(estimated.grid, spacing_m=(0.001, 0.002, 0.003)),
        requested_spacing_m=(0.004, 0.004, 0.004),
        thinnest_wall_uncertainty_m=0.0,
        thinnest_wall_m=0.005,
        fill_check=dataclasses.replace(
            fill,
            # Just beyond the tolerance of 30 %, so the deviation needs more than one decimal.
            voxel_volume_m3=1.3004e-3,
            mesh_volume_m3=1e-3,
            unresolved_surface_fraction=0.0123456,
            unresolved_gap_fraction=0.0234567,
            thin_section_m=0.006,
            thin_section_fraction=0.0345678,
        ),
        located_fill_check=dataclasses.replace(
            located,
            samples=np.array([10, 20, 30, 40]),
            unresolved_surface_samples=np.array([5, 0, 0, 0]),
            unresolved_gap_samples=np.array([3, 4, 0, 0]),
            thin_section_samples=np.array([9, 9, 9, 9]),
            thin_section_hits=np.array([6, 6, 1, 0]),
        ),
    )
    lines = _lines(generated)
    expected = {
        "spacing (x, y, z)": "1 x 2 x 3 mm",
        "requested spacing": "4 mm (chosen from the thinnest wall)",
        "thinnest wall": "5 mm (estimated)",
        "voxel volume": "1300.4 cm3",
        "model volume": "1000 cm3",
        "voxel volume deviation": "+30.04 %",
        "surface with no inside voxel nearby": "1.23 %",
        "surface with no outside voxel nearby": "2.35 %",
        "surface on too thin sections (below 6 mm)": "3.46 %",
        "located, no inside voxel nearby": "5 of 100 samples, on 1 triangles",
        "located, no outside voxel nearby": "7 of 100 samples, on 2 triangles",
        "located, too thin sections": "13 of 36 samples, on 3 triangles",
    }
    assert {label: lines.get(label) for label in expected} == expected


def test_the_decimal_separator_changes_every_number_and_nothing_else(
    estimated: GeneratedVoxelGrid,
) -> None:
    generated = dataclasses.replace(estimated, min_voxels_across_wall=4.5)
    point, comma = _figures(generated), _figures(generated, ",")

    def swapped(value: MeshValue) -> MeshValue:
        return MeshValue(value.text.replace(".", ","), value.unit)

    for quantity, figure in point.items():
        limit = figure.limit
        assert comma[quantity] == dataclasses.replace(
            figure,
            values=tuple(swapped(value) for value in figure.values),
            limit=None if limit is None else swapped(limit),
        )
    assert comma[_Q.VOLUME_DEVIATION].values == (MeshValue("+0,0", "%"),)
    assert comma[_Q.VOXELS_ACROSS_THINNEST_WALL].limit == MeshValue("4,5")


def test_a_grid_without_the_located_check_is_refused(given_wall: GeneratedVoxelGrid) -> None:
    without_check = dataclasses.replace(given_wall, fill_check=None)
    without_located = dataclasses.replace(given_wall, located_fill_check=None)
    for generated in (without_check, without_located):
        with pytest.raises(ValueError, match="no located fill check"):
            mesh_figures(generated, import_warnings=0)


def test_the_command_has_words_for_every_quantity_and_state() -> None:
    assert set(cli_mesh._LABELS) == {quantity.value for quantity in MeshQuantity}
    assert set(cli_mesh._STATES) == {state.value for state in MeshState}


def test_the_module_does_not_load_qt() -> None:
    probe = (
        "import sys\n"
        "import mrfoundry.app.mesh_figures\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6')))\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "[]"


def test_the_module_does_not_load_a_command_module() -> None:
    probe = (
        "import sys\n"
        "import mrfoundry.app.mesh_figures\n"
        "print(sorted(m for m in sys.modules if m.startswith('mrfoundry.app.cli')))\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "[]"


def test_the_model_volume_of_an_unknown_orientation_is_not_determined() -> None:
    faces = np.array(_SOLID.faces)
    faces[0] = faces[0, ::-1]
    mesh = SurfaceMesh.from_arrays(_SOLID.vertices_m, faces)
    generated = generate_voxel_grid(mesh, mm_to_m(5.0), locate_quality=True)
    figures = _figures(generated)
    for quantity in (_Q.MODEL_VOLUME, _Q.VOLUME_DEVIATION):
        assert figures[quantity] == MeshFigure(quantity, (), MeshState.NOT_DETERMINED)
    lines = _lines(generated)
    assert lines["model volume"] == "not determined"
    assert lines["voxel volume deviation"] == "not determined"
