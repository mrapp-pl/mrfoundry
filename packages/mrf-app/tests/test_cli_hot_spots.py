"""``mrf hot-spots`` on small T0 projects (two cubes joined by a bar, a single cube)."""

import argparse
import dataclasses
import io
import itertools
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison
from mrfoundry.analysis.hot_spot_convergence import NeckComparison, compare_hot_spots
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
    HotSpotAnalysis,
    find_hot_spots,
)
from mrfoundry.app import cli
from mrfoundry.app.cli_hot_spots import (
    _neck_comparison_line,
    _print_convergence,
    _print_convergence_cost,
    _print_route_comparison,
    _radius_uncertainty,
    _spacing,
    _uncertainty,
    _undecided_lines,
    run_hot_spots,
)
from mrfoundry.app.feeding_zone_extras_job import run_hot_spot_convergence
from mrfoundry.app.feeding_zone_rows import MISSING_ASCII, undecided_percent_text, zone_rows
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.hot_spot_cost import convergence_check_cost
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.position_text import format_position_mm
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import CellLimitError, VolumeFallback, generate_voxel_grid
from mrfoundry.mesh.narrow_places import PLACE_RESOLVED
from mrfoundry.project import AnalysisWarning, load_project, save_project
from mrfoundry.report import render_html
from mrfoundry.workflow import (
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

CLI_TIMEOUT_S = 120
_Point = tuple[float, float, float]
_Boxes = list[tuple[_Point, _Point]]
# Two 40 mm cubes joined by a 10 mm bar, in meters.
DUMBBELL = [
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
    ((0.04, 0.015, 0.015), (0.08, 0.025, 0.025)),
]
CUBE = [((0.0, 0.0, 0.0), (0.04, 0.04, 0.04))]
# The example of issue #2206: two separate cubes with a 1 mm gap, which the grid closes.
TWO_CUBES = [
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.041, 0.0, 0.0), (0.081, 0.04, 0.04)),
]
# Two 60 mm legs with 13 mm walls: at 9 mm the voxel volume is far from the model volume.
ANGLE = [
    ((0.0, 0.0, 0.0), (0.06, 0.013, 0.06)),
    ((0.0, 0.013, 0.0), (0.013, 0.06, 0.06)),
]
# A fictitious bar, 8 mm thick.
THIN_BAR = [((0.0, 0.0, 0.0), (0.1, 0.04, 0.008))]
# A 0.4 mm cube: its size suggests a wrong length unit, which the import warns about.
TINY_CUBE = [((0.0, 0.0, 0.0), (0.0004, 0.0004, 0.0004))]


# The examples of issue #1942: solids far from the origin, as in assembly coordinates.
FAR_OFFSET_M = (12.0, -3.0004, 2.50025)
FAR_DUMBBELL = [
    (
        tuple(c + o for c, o in zip(low, FAR_OFFSET_M, strict=True)),
        tuple(c + o for c, o in zip(high, FAR_OFFSET_M, strict=True)),
    )
    for low, high in DUMBBELL
]
TWO_BOXES = [
    ((12.012, 0.0, 0.0), (12.020, 0.008, 0.008)),
    ((12.0205, 0.0, 0.0), (12.0265, 0.006, 0.006)),
]


def _project(
    folder: Path,
    boxes: list,  # type: ignore[type-arg]
    name: str,
    *,
    field: bool = True,
    spacing_mm: str = "4",
    thinnest_wall_mm: str | None = None,
) -> Path:
    stl = folder / f"{name}.stl"
    boxes_union_mesh(boxes).export(stl, file_type="stl")
    project = folder / f"{name}.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    args = ["analyze", str(project), "--spacing-mm", spacing_mm]
    if thinnest_wall_mm is not None:
        args += ["--thinnest-wall-mm", thinnest_wall_mm]
    if not field:
        args.append("--no-field")
    assert cli.main(args) == cli.EXIT_OK
    return project


# Half a voxel diagonal is 3.464 mm at 4 mm, more than the radius of 3 mm.
NECK_UNCERTAINTY = (
    "(the true radius can be up to 3 mm smaller or 3.464 mm larger because of the voxel grid; "
    "the grid cannot tell whether the zones are connected here)"
)


@pytest.fixture(scope="module")
def dumbbell(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _project(tmp_path_factory.mktemp("hs"), DUMBBELL, "dumbbell")


def test_dumbbell_lists_two_zones_in_mm(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = dumbbell.read_bytes()
    code = cli.main(["hot-spots", str(dumbbell)])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "zones: 2" in out
    assert "zone 1:" in out
    assert "zone 2:" in out
    # the values of the example in docs/cli.md (the last line, the time, varies)
    assert out.splitlines()[:-1] == [
        f"hot spots of {dumbbell} (analysis 1, geometric method)",
        "min prominence: 6.928 mm",
        "zones: 2",
        "zone 1: position (22, 18, 18) mm, r = 18 mm, prominence -, V = 66 cm3, "
        "M = 6.408 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 2.809, warnings: 0",
        "zone 2: position (98, 18, 18) mm, r = 18 mm, prominence 15 mm, V = 66 cm3, "
        "M = 6.408 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 2.809, warnings: 0",
        "radii: the largest sphere at a zone can have a radius up to 3.464 mm larger than r "
        "because of the voxel grid",
        "necks: 1",
        f"neck: zones 1-2, radius 3 mm {NECK_UNCERTAINTY}",
        "volumes: exact, from the part of every voxel that is metal",
        "k = r / M is a number for comparison only, not a classification",
        "warnings: 1",
    ]
    # safe for the Windows console code pages; the folder of the project can have any name
    assert out.replace(str(dumbbell), "").isascii()
    assert dumbbell.read_bytes() == before  # nothing is stored


def _warning_lines(err: str) -> list[str]:
    return [line for line in err.splitlines() if line.startswith("warning: ")]


def _warning_total(out: str) -> int:
    (line,) = [line for line in out.splitlines() if line.startswith("warnings: ")]
    return int(line.removeprefix("warnings: "))


def _stored_warning_lines(project: Path, number: int) -> list[str]:
    record = load_project(project).project.analyses[number - 1]
    return [f"warning: {warning.message}" for warning in record.warnings]


def test_stored_warning_about_a_closed_gap_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2206: the table looked clean although the grid had closed the gap."""
    project = _project(tmp_path, TWO_CUBES, "two", spacing_mm="4.5")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    (line,) = _warning_lines(captured.err)  # one gap, one warning (issue #2681)
    assert "1 pair (1 joined by the grid, 0 kept apart): 1 mm apart at (" in line
    assert [line] == _stored_warning_lines(project, 1)
    assert "zones: 1" in captured.out  # the two cubes became one
    assert _warning_total(captured.out) == 1


# Meters. A block, a bar, a block and a fin of 1 mm that no voxel of 5 mm finds.
FIN = ((0.18, 0.0, 0.0306), (0.23, 0.06, 0.0316))
TWO_BLOCKS_AND_FIN = [
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.13, 0.04, 0.04)),
    ((0.13, 0.0, 0.0), (0.18, 0.06, 0.06)),
    FIN,
]


@pytest.fixture
def counted_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every volume counted in voxels, as for a model without usable volume fractions: surface with
    no voxel near it stays missing from the modulus then."""
    monkeypatch.setattr(
        "mrfoundry.mesh.volume_attribution._fraction_source",
        lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
    )


def _surface_of(err: str) -> list[str]:
    """What each warning about missing cooling surface is about."""
    return re.findall(r"cooling surface of (.+?) has no voxel", err)


def _call_the_casting_region_1(project: Path) -> None:
    """Give the stored warnings the words of a version before issue #2641."""
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    warnings = tuple(
        w.model_copy(update={"message": w.message.replace("of the casting has", "of region 1 has")})
        for w in record.warnings
    )
    assert warnings != tuple(record.warnings)
    changed = record.model_copy(update={"warnings": warnings})
    save_project(loaded.project.model_copy(update={"analyses": [changed]}), project, loaded.files)


@pytest.mark.usefixtures("counted_volume")
def test_a_warning_about_the_modulus_names_the_casting_or_the_zone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2641: the one of the casting and that of zone 1 both said "region 1"."""
    project = _project(tmp_path, TWO_BLOCKS_AND_FIN, "fin", spacing_mm="5")
    assert _surface_of(capsys.readouterr().err) == ["the casting"]
    for _old in (False, True):
        assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
        assert _surface_of(capsys.readouterr().err) == ["the casting", "zone 1", "zone 2"]
        if not _old:
            _call_the_casting_region_1(project)


@pytest.mark.usefixtures("counted_volume")
def test_the_warning_of_a_casting_with_one_zone_is_printed_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, TWO_BLOCKS_AND_FIN[2:], "block", spacing_mm="5")
    capsys.readouterr()
    for _old in (False, True):
        assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
        out, err = capsys.readouterr()
        assert "zones: 1" in out
        assert _surface_of(err) == ["the casting"]
        if not _old:
            _call_the_casting_region_1(project)


def _with_version(project: Path, copy: Path, version: str) -> Path:
    """A copy of a project whose first analysis says that another version made it."""
    with zipfile.ZipFile(project) as source, zipfile.ZipFile(copy, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "project.json":
                data = json.loads(content)
                data["analyses"][0]["version"] = version
                content = json.dumps(data).encode()
            target.writestr(name, content)
    return copy


def test_no_limit_of_the_radii_for_a_field_of_version_5(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Measured to the surface, but to a wrong one where a body runs through itself.
    old = _with_version(dumbbell, tmp_path / "old.mrcast", "5")
    assert cli.main(["hot-spots", str(old), "--analysis", "1"]) == cli.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    assert "radii: uncertainty of r not known for this analysis: see the warnings" in lines


def test_the_notice_of_an_old_distance_field_comes_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2579: the field of an older analysis version was used without a word."""
    project = _project(tmp_path, TWO_CUBES, "two", spacing_mm="4.5")
    old = _with_version(project, tmp_path / "old.mrcast", "4")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(old)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "radii: uncertainty of r not known: the distances were not" in captured.out
    lines = _warning_lines(captured.err)
    assert "stored by an older distance analysis (v4, current v" in lines[0]
    assert lines[1:] == _stored_warning_lines(old, 1)
    assert len(lines) > 1  # there are stored ones
    assert _warning_total(captured.out) == len(lines)


@pytest.mark.parametrize("version", [str(int(ANALYSIS_VERSION) + 1), "9" * 400])
def test_the_first_warning_says_that_a_newer_analysis_stored_the_field(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], version: str
) -> None:
    """Issue #2580: it advises to update the program, not to repeat the analysis with it."""
    newer = _with_version(dumbbell, tmp_path / "newer.mrcast", version)
    capsys.readouterr()
    assert cli.main(["hot-spots", str(dumbbell), "--analysis", "1"]) == cli.EXIT_OK
    current = capsys.readouterr()
    assert cli.main(["hot-spots", str(newer), "--analysis", "1"]) == cli.EXIT_OK
    captured = capsys.readouterr()
    lines = _warning_lines(captured.err)
    assert "stored by a newer version of mrFOUNDRY" in lines[0]
    assert f"v{version}, this program v{ANALYSIS_VERSION}" in lines[0]
    assert lines[0].endswith("update mrFOUNDRY")
    assert "run the analysis again" not in captured.err
    assert lines[1:] == _warning_lines(current.err)
    assert _warning_total(captured.out) == len(lines)
    assert "radii: uncertainty of r not known for this analysis" in captured.out
    zones = [line for line in captured.out.splitlines() if line.startswith("zone")]
    assert zones == [line for line in current.out.splitlines() if line.startswith("zone")]


# The text of the warning about overlapping bodies up to #2561, for the project below.
OLD_OVERLAP_TEXT = (
    "2 of the 2 closed shells of the surface (separate bodies) intersect or lie inside one "
    "another; the analysis uses their union, but the volume enclosed by the surface (0.000224 m3) "
    "counts the overlap more than once; merge the bodies in CAD if they form one casting"
)


def _filled_void_project(folder: Path) -> Path:
    """A fictitious 60 mm block with a 20 mm void whose normals point the wrong way."""
    block = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [60.0, 60.0, 60.0]])
    void = trimesh.creation.box(bounds=[[20.0, 20.0, 20.0], [40.0, 40.0, 40.0]])
    stl, project = folder / "void.stl", folder / "void.mrcast"
    trimesh.util.concatenate([block, void]).export(stl)  # type: ignore[no-untyped-call]
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
    return project


def test_a_reworded_import_warning_is_printed_once_in_the_words_of_today(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2642: the old text advised to merge a void, the new one advises against it."""
    project = _filled_void_project(tmp_path)
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    new = capsys.readouterr()
    (today,) = _warning_lines(new.err)
    assert "do not merge a void or the space of a core, which would delete it" in today

    loaded = load_project(project)
    (record,) = loaded.project.analyses
    (overlap,) = record.warnings
    assert overlap.message != OLD_OVERLAP_TEXT
    reworded = overlap.model_copy(update={"message": OLD_OVERLAP_TEXT})
    # Neither comes from reading this model: one of its import, one that only shares the code.
    gone = AnalysisWarning(code="unit_ignored", message="fictitious unit", quantity="import")
    other = AnalysisWarning(code=overlap.code, message="fictitious other", quantity="other")
    old = tmp_path / "old.mrcast"
    with zipfile.ZipFile(project) as source, zipfile.ZipFile(old, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "project.json":
                data = json.loads(content)
                data["analyses"][0]["warnings"] = [
                    warning.model_dump(mode="json") for warning in (reworded, gone, other)
                ]
                content = json.dumps(data).encode()
            target.writestr(name, content)
    assert cli.main(["hot-spots", str(old)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert _warning_lines(captured.err) == [
        "warning: fictitious unit",
        "warning: fictitious other",
        today,
    ]
    assert _warning_total(captured.out) == 3

    # The report: the text of today stays with its figures, the old advice is gone.
    assert today.removeprefix("warning: ") in render_html(loaded, project_sha256="0" * 64)
    report = render_html(load_project(old), project_sha256="0" * 64)
    assert "merge the bodies in CAD" not in report
    assert "fictitious unit" in report


def test_an_import_warning_in_the_words_of_today_keeps_its_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The import warning is stored before those of the grid, and is printed there."""
    small = [
        ((0.0, 0.0, 0.0), (0.0004, 0.0004, 0.0004)),
        ((0.00041, 0.0, 0.0), (0.0008, 4e-4, 4e-4)),
    ]
    project = _project(tmp_path, small, "small", spacing_mm="0.045")
    stored = _stored_warning_lines(project, 1)
    assert len(stored) > 1
    assert load_project(project).project.analyses[0].warnings[0].quantity == "import"
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    assert _warning_lines(capsys.readouterr().err)[: len(stored)] == stored


def test_stored_warnings_come_before_those_of_the_hot_spot_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The volume counted in voxels, as for a model without usable volume fractions.
    monkeypatch.setattr(
        "mrfoundry.mesh.volume_attribution._fraction_source",
        lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
    )
    project = _project(tmp_path, ANGLE, "angle", spacing_mm="9")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    lines = _warning_lines(captured.err)
    (casting,) = [i for i, line in enumerate(lines) if "the modulus is unreliable" in line]
    (zones,) = [i for i, line in enumerate(lines) if "the zone moduli are unreliable" in line]
    assert lines[casting] in _stored_warning_lines(project, 1)
    assert casting < zones
    assert _warning_total(captured.out) == len(lines)


def test_thin_wall_found_by_both_steps_is_printed_once(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The analysis and the hot spot step word the same finding differently."""
    (stored,) = _stored_warning_lines(dumbbell, 1)
    assert "only about 2.00 voxels across the thinnest wall" in stored
    assert cli.main(["hot-spots", str(dumbbell)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    (line,) = _warning_lines(captured.err)
    assert "only about 2.00 voxels across the thinnest wall of the casting" in line
    assert "so the hot spots, feeding zones and necks in it" in line
    assert _warning_total(captured.out) == 1


def _wall_warnings_of_the_bar(
    folder: Path, capsys: pytest.CaptureFixture[str], thinnest_wall_mm: str
) -> tuple[str, list[str]]:
    """The stored warning of the thin bar with a given wall, and the lines about the thinnest
    wall of the casting that ``mrf hot-spots`` prints (not the one about hot spot 1)."""
    project = _project(folder, THIN_BAR, "bar", thinnest_wall_mm=thinnest_wall_mm)
    (stored,) = _stored_warning_lines(project, 1)
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    lines = _warning_lines(captured.err)
    assert _warning_total(captured.out) == len(lines)
    return stored, [line for line in lines if " voxels across " in line]


def test_given_wall_equal_to_the_estimate_is_printed_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2317: the counts 2.0 (given) and 2.0000000949949026 (estimate) both read 2.00."""
    stored, walls = _wall_warnings_of_the_bar(tmp_path, capsys, "8")
    assert "only 2.00 voxels across a wall of 8 mm" in stored
    (line,) = walls
    assert "only about 2.00 voxels across the thinnest wall of the casting" in line


def test_given_wall_that_reads_differently_from_the_estimate_is_printed_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stored, walls = _wall_warnings_of_the_bar(tmp_path, capsys, "7")
    assert "only 1.75 voxels across a wall of 7 mm" in stored
    assert walls[0] == stored
    (line,) = walls[1:]
    assert "only about 2.00 voxels across the thinnest wall of the casting" in line


def test_import_warning_stored_and_read_again_is_printed_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, TINY_CUBE, "tiny", spacing_mm="0.05")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    (line,) = _warning_lines(captured.err)
    assert "check the length unit of the file" in line
    assert _warning_total(captured.out) == 1


def test_import_warning_missing_from_the_analysis_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The model is read again, so a warning of this reading counts even if none is stored."""
    project = _project(tmp_path, TINY_CUBE, "tiny", spacing_mm="0.05")
    loaded = load_project(project)
    (record,) = loaded.project.analyses
    cleared = record.model_copy(update={"warnings": []})
    save_project(
        loaded.project.model_copy(update={"analyses": [cleared]}),
        project,
        loaded.files,
        provenance=loaded.provenance,
    )
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    (line,) = _warning_lines(captured.err)
    assert "check the length unit of the file" in line
    assert _warning_total(captured.out) == 1


def test_warnings_are_those_of_the_chosen_analysis(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, TWO_CUBES, "two", spacing_mm="4.5")
    # Two voxels are less than the gap of 1 mm, so this analysis has nothing to warn about.
    assert cli.main(["analyze", str(project), "--spacing-mm", "0.49"]) == cli.EXIT_OK
    assert _stored_warning_lines(project, 2) == []
    for number, expected in (("1", 1), ("2", 0)):
        capsys.readouterr()
        assert cli.main(["hot-spots", str(project), "--analysis", number]) == cli.EXIT_OK
        captured = capsys.readouterr()
        assert len(_warning_lines(captured.err)) == expected
        assert _warning_total(captured.out) == expected


def test_the_total_counts_the_warnings_of_the_checks_too(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check at h repeats the warning of the hot spot step; it is printed once."""
    code = cli.main(["hot-spots", str(dumbbell), "--convergence", "--riser-zone", "1"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    lines = _warning_lines(captured.err)
    assert len(lines) == len(set(lines)) == 2
    assert "Heuvers criterion" in lines[-1]
    assert _warning_total(captured.out) == 2


def test_numbers_are_the_ones_of_the_zone_table(dumbbell: Path) -> None:
    """The CLI prints the text of ``feeding_zone_rows`` (the same digits)."""
    out = io.StringIO()
    args = argparse.Namespace(
        project=str(dumbbell),
        analysis=None,
        min_prominence_mm=None,
        convergence=False,
        riser_zone=None,
    )
    assert run_hot_spots(args, out, io.StringIO()) == 0
    loaded = load_project(dumbbell)
    field = load_distance_field(loaded, loaded.project.analyses[-1])
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    rows = zone_rows(
        analyze_hot_spots(field, mesh).zones, field.grid.spacing_m, missing=MISSING_ASCII
    )
    lines = [line for line in out.getvalue().splitlines() if line.startswith("zone ")]
    assert len(lines) == len(rows) == 2
    for line, row in zip(lines, rows, strict=True):
        assert f"({', '.join(row.position_mm)}) mm" in line
        assert f"V = {row.volume_cm3} cm3," in line
        assert f"M = {row.modulus_mm} mm," in line
        assert f"A cooling = {row.cooling_area_cm2} cm2," in line
        assert f"A contact = {row.contact_area_cm2} cm2," in line
        assert f"k = {row.shape_factor}," in line


def test_single_cube_has_one_zone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _project(tmp_path, CUBE, "cube")
    assert cli.main(["hot-spots", str(project), "--analysis", "1"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "zones: 1" in out
    assert "prominence -," in out  # the highest hot spot has no prominence


def test_project_without_field_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, CUBE, "nofield", field=False)
    capsys.readouterr()
    code = cli.main(["hot-spots", str(project)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert "--no-field" in captured.err
    assert captured.out == ""


def test_project_without_analysis_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl = tmp_path / "c.stl"
    boxes_union_mesh(CUBE).export(stl, file_type="stl")
    project = tmp_path / "c.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_ERROR
    assert "no analysis" in capsys.readouterr().err


def test_analysis_number_out_of_range_is_an_error(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["hot-spots", str(dumbbell), "--analysis", "5"]) == cli.EXIT_ERROR
    assert "the project has 1 analysis, no analysis 5" in capsys.readouterr().err


def test_missing_project_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["hot-spots", str(tmp_path / "none.mrcast")]) == cli.EXIT_ERROR
    assert "not found" in capsys.readouterr().err


# spacings as stored by `mrf analyze` for a 50 x 40 x 30 mm block (float32-rounded per
# axis, so the edges of a cubic voxel differ in the last bits): --spacing-mm 2 and 1.7
_STORED_CUBIC_2MM_M = (0.0020000000298023225, 0.0019999999552965165, 0.0019999999552965165)
_STORED_CUBIC_1_667MM_M = (0.0016666666915019354, 0.0016666666294137638, 0.0016666666294137638)


@pytest.mark.parametrize(
    ("spacing_m", "expected"),
    [(_STORED_CUBIC_2MM_M, "2"), (_STORED_CUBIC_1_667MM_M, "1.667")],
)
def test_spacing_of_a_stored_cubic_voxel_is_one_length(
    spacing_m: tuple[float, float, float], expected: str
) -> None:
    assert len(set(spacing_m)) > 1  # the edges are not equal floats
    assert _spacing(spacing_m) == expected


def test_spacing_of_an_anisotropic_voxel_prints_three_edges() -> None:
    assert _spacing((0.002, 0.0025, 0.0016666666294137638)) == "2 x 2.5 x 1.667"


@pytest.mark.parametrize("bad", [["--min-prominence-mm", "-1"], ["--analysis", "0"]])
def test_invalid_options_exit_with_2(dumbbell: Path, bad: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["hot-spots", str(dumbbell), *bad])
    assert exc.value.code == cli.EXIT_USAGE


def test_large_prominence_leaves_one_zone(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["hot-spots", str(dumbbell), "--min-prominence-mm", "1000"]) == cli.EXIT_OK
    assert "zones: 1" in capsys.readouterr().out


def test_convergence_prints_h_and_half_h(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = dumbbell.read_bytes()
    assert cli.main(["hot-spots", str(dumbbell), "--convergence"]) == cli.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    start = out.index("convergence: spacing h = 4 mm, h/2 = 2 mm")
    # values of an actual run on the dumbbell at 4 mm (the zone table above is unchanged)
    assert out[start:] == [
        "convergence: spacing h = 4 mm, h/2 = 2 mm",
        "hot spots: 2 at h, 2 at h/2, 2 matched",
        "match: zone 1 at h = zone 1 at h/2: position (22, 18, 18) mm -> (21, 19, 19) mm, "
        "shift 1.732 mm, offset 1.732 mm (limit 5.196 mm), r = 18 -> 19 mm",
        "match: zone 2 at h = zone 2 at h/2: position (98, 18, 18) mm -> (99, 19, 19) mm, "
        "shift 1.732 mm, offset 1.732 mm (limit 5.196 mm), r = 18 -> 19 mm",
        "neck match: zones 1-2 at h = zones 1-2 at h/2: radius 3 -> 4 mm, change 1 mm "
        "(limit 3.859 mm), true radius 0 to 6.464 mm by the grid at h, 3.606 to 5.732 mm at h/2",
        "largest shift 1.732 mm, largest offset 1.732 mm, limit 5.196 mm",
        "result: converged: every hot spot has a counterpart on the other grid and its "
        "position is within its offset limit (the shift can exceed the limit where the "
        "geometry does not fix one position); the necks change by no more than their limits, "
        "which does not show that a radius is accurate (see the true radius that each grid "
        "allows) (the grid at h has 1 warning)",
    ]
    assert "zones: 2" in out
    assert not any(line.startswith("feeding routes") for line in out)
    assert dumbbell.read_bytes() == before  # nothing is stored


def test_convergence_over_the_cell_limit_keeps_the_results_at_h(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2405: the finished zones were lost and the advice was to raise ``max_cells``."""

    def without_time(out: str) -> list[str]:
        return [line for line in out.splitlines() if not line.startswith("total time: ")]

    args = ["hot-spots", str(dumbbell), "--riser-zone", "1"]
    assert cli.main(args) == cli.EXIT_OK
    plain = capsys.readouterr()

    def over_the_limit(*_args: object) -> None:
        raise CellLimitError(
            "the grid would have 11 cells, more than max_cells=10; "
            "use a coarser spacing or raise max_cells"
        )

    monkeypatch.setattr(
        "mrfoundry.app.feeding_zone_extras_job.run_hot_spot_convergence", over_the_limit
    )
    assert cli.main([*args, "--convergence"]) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert "zones: 2" in captured.out
    assert "feeding routes: riser zones 1" in captured.out
    assert without_time(captured.out) == without_time(plain.out)
    *warnings, error = captured.err.splitlines()
    assert warnings == plain.err.splitlines()  # the warnings at h are kept too
    assert error == (
        "error: the convergence check needs a finer grid (h/2), which would exceed the cell "
        "limit: the grid would have 11 cells, more than max_cells=10; the results at h are "
        "printed on stdout; for the check, run a coarser analysis first "
        "(mrf analyze --spacing-mm), or run without --convergence"
    )


_RUN_MRF_OVER_THE_CELL_LIMIT = """
import sys
from mrfoundry.app import cli, feeding_zone_extras_job
from mrfoundry.mesh import CellLimitError

def over_the_limit(*args):
    raise CellLimitError("too many cells; raise max_cells")

feeding_zone_extras_job.run_hot_spot_convergence = over_the_limit
sys.exit(cli.main(sys.argv[1:]))
"""


def test_convergence_over_the_cell_limit_without_a_reader_of_stdout_exits_with_1(
    dumbbell: Path,
) -> None:
    """The buffered results must not fail again in Python's flush at shutdown (exit code 120)."""
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                _RUN_MRF_OVER_THE_CELL_LIMIT,
                "hot-spots",
                str(dumbbell),
                "--convergence",
            ],
            stdout=write_end,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": ""},
            timeout=CLI_TIMEOUT_S,
            check=False,
        )
    finally:
        os.close(write_end)
    assert result.returncode == cli.EXIT_ERROR
    assert "error: the convergence check needs a finer grid (h/2)" in result.stderr
    assert "Exception ignored" not in result.stderr


def test_the_check_hands_over_the_voxels_in_the_metal_and_the_cells_of_the_box(
    dumbbell: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2619: the cost counts the whole box, not only the metal."""
    counts: list[tuple[int, int]] = []

    def cost(inside_voxels: int, *, cells_at_h: int) -> object:
        counts.append((inside_voxels, cells_at_h))
        return convergence_check_cost(inside_voxels, cells_at_h=cells_at_h)

    monkeypatch.setattr("mrfoundry.app.hot_spot_cost.convergence_check_cost", cost)
    assert cli.main(["hot-spots", str(dumbbell), "--convergence"]) == cli.EXIT_OK
    capsys.readouterr()
    loaded = load_project(dumbbell)
    grid = load_distance_field(loaded, loaded.project.analyses[-1]).grid
    assert counts == [(int(np.count_nonzero(grid.mask)), grid.mask.size)]
    assert grid.mask.size > np.count_nonzero(grid.mask)


def test_the_command_prints_the_cost_note_once_before_a_large_check(
    dumbbell: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2871: no test noticed when the command did not print the note."""
    large = convergence_check_cost(700_000, cells_at_h=3_000_000)
    note = io.StringIO()
    _print_convergence_cost(large, note)  # its text is checked in the next test
    assert note.getvalue().startswith("note: the convergence check at h/2 ")
    err_before_check: list[str] = []

    def cost(_inside_voxels: int, *, cells_at_h: int) -> object:
        return large

    def check(*args: Any) -> object:
        err_before_check.append(capsys.readouterr().err)
        return run_hot_spot_convergence(*args)

    monkeypatch.setattr("mrfoundry.app.hot_spot_cost.convergence_check_cost", cost)
    monkeypatch.setattr("mrfoundry.app.feeding_zone_extras_job.run_hot_spot_convergence", check)
    assert cli.main(["hot-spots", str(dumbbell), "--convergence"]) == cli.EXIT_OK
    assert err_before_check == [note.getvalue()]
    assert "note: the convergence check" not in capsys.readouterr().err


@pytest.mark.parametrize("over_the_limit", [True, False])
def test_the_command_prints_no_cost_of_a_check_over_the_cell_limit(
    dumbbell: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    over_the_limit: bool,
) -> None:
    """Issue #3065: the note gave time and memory directly above the error about the limit."""
    loaded = load_project(dumbbell)
    spacing_m = loaded.project.analyses[-1].spacing_m
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    fine = generate_voxel_grid(mesh, [step / 2 for step in spacing_m])
    limit = fine.grid.cell_count - (1 if over_the_limit else 0)
    monkeypatch.setattr("mrfoundry.app.feeding_zone_extras_job.MAX_CELLS", limit)
    large = convergence_check_cost(700_000, cells_at_h=3_000_000)
    monkeypatch.setattr(
        "mrfoundry.app.hot_spot_cost.convergence_check_cost", lambda *_args, **_options: large
    )
    code = cli.main(["hot-spots", str(dumbbell), "--convergence"])
    captured = capsys.readouterr()
    assert "zones: 2" in captured.out
    if not over_the_limit:
        assert code == cli.EXIT_OK
        assert captured.err.startswith("note: the convergence check at h/2 ")
        assert "convergence: spacing h" in captured.out
        return
    assert code == cli.EXIT_ERROR
    assert "note: the convergence check" not in captured.err
    assert "convergence: spacing h" not in captured.out
    assert captured.err.splitlines()[-1].startswith(
        "error: the convergence check needs a finer grid (h/2), which would exceed the cell "
        f"limit: the grid would have {limit + 1} cells, more than max_cells={limit}; "
    )


def test_convergence_cost_note_only_from_the_size_the_window_asks() -> None:
    """Same threshold as the window's question (625 000 inside voxels or 2.5 million cells at h)."""
    small = io.StringIO()
    _print_convergence_cost(convergence_check_cost(624_999, cells_at_h=2_499_999), small)
    assert small.getvalue() == ""
    large = io.StringIO()
    # 3 000 000 cells x 250 B + 700 000 voxels x 543 B = 1.05 GiB
    _print_convergence_cost(convergence_check_cost(700_000, cells_at_h=3_000_000), large)
    assert large.getvalue() == (
        "note: the convergence check at h/2 runs on about 5 600 000 inside voxels and 24 000 000 "
        "cells in the box around the solid (700 000 and 3 000 000 at h, times 8); the whole check "
        "took about 5.0 to 41.4 s on the measurement computer for shapes with few triangles and "
        "1 million inside voxels or more at h; a model with many triangles can take longer, even "
        "with fewer voxels; memory estimate about 1.1 GiB, from the cells of the box and the "
        "inside voxels at h; each figure comes from one computer only and is a rough guide: a "
        "slower computer takes longer\n"
    )


def test_riser_zone_prints_routes(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["hot-spots", str(dumbbell), "--riser-zone", "1"]) == cli.EXIT_OK
    captured = capsys.readouterr()
    out = captured.out.splitlines()
    start = out.index("feeding routes: riser zones 1")
    assert out[start:] == [
        "feeding routes: riser zones 1",
        "route: zone 2 to riser zone 1 via 2 -> 1, bottleneck radius 3 mm, max deficit 15 mm",
        f"neck: zones 1-2, radius 3 mm {NECK_UNCERTAINTY}, far peak zone 2 r = 18 mm, "
        "deficit 15 mm",
        "unfed zones: none",
    ]
    assert not any(line.startswith("convergence") for line in out)
    assert "Heuvers criterion" in captured.err  # the warning of the route goes to stderr
    assert captured.out.replace(str(dumbbell), "").isascii()  # the folder can have any name


def test_both_checks_compare_the_routes(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["hot-spots", str(dumbbell), "--convergence", "--riser-zone", "1"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    # the values of the example in docs/cli.md
    assert captured.out.splitlines()[-4:] == [
        "unfed zones: none",
        "route match: zone 2 at h = zone 2 at h/2: same route 2 -> 1, max deficit 15 -> 15 mm",
        "route limit: zone 2: change of the max deficit up to 5.591 mm, true deficit "
        "11.54 to 21.46 mm by the grid at h, 13.27 to 17.13 mm at h/2",
        "route result: converged: every zone is fed on both grids or on none, and no largest "
        "deficit changes by more than its limit",
    ]


def test_the_route_limit_does_not_depend_on_the_unit_of_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #2954: the deficits are equal at h and h/2 up to the last digits. Away from the origin
    # the rounding of the coordinates in the file, different in every unit, is the larger part.
    boxes_mm = [
        ((0, -22, -22), (44, 22, 22)),
        ((44, -4, -4), (58, 4, 4)),
        ((58, -20, -20), (98, 20, 20)),
        ((98, -7, -7), (112, 7, 7)),
        ((112, -16, -16), (144, 16, 16)),
    ]
    offset_mm = np.array([78.7, 79.0, 5.4])
    limits = {}
    for unit, scale in (("m", 1e-3), ("mm", 1.0), ("in", 1 / 25.4)):
        mesh = boxes_union_mesh(boxes_mm)
        mesh.vertices = (np.asarray(mesh.vertices) + offset_mm) * scale
        stl, project = tmp_path / f"{unit}.stl", tmp_path / f"{unit}.mrcast"
        mesh.export(stl, file_type="stl")
        assert cli.main(["import", str(stl), "--unit", unit, "-o", str(project)]) == cli.EXIT_OK
        assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
        capsys.readouterr()
        args = ["hot-spots", str(project), "--convergence", "--riser-zone", "1"]
        assert cli.main(args) == cli.EXIT_OK
        printed = capsys.readouterr().out.splitlines()
        limits[unit] = [
            line.partition(", true")[0] for line in printed if line.startswith("route limit")
        ]
    assert limits["m"] == limits["mm"] == limits["in"]
    assert "route limit: zone 2: change of the max deficit up to 5.747 mm" in limits["m"]


def test_with_a_riser_on_every_zone_there_is_no_route_to_compare(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    risers = ["--riser-zone", "1", "--riser-zone", "2"]
    assert cli.main(["hot-spots", str(dumbbell), "--convergence", *risers]) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[-1] == (
        "route result: no zone without a riser, so there is no route to compare"
    )


def test_a_route_that_depends_on_the_grid_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The plate of issue #2491: at h the route of zone 4 takes the way past the largest block.
    boxes = [
        ((0.0, 0.0, 0.0), (0.13, 0.13, 0.0084)),
        ((0.0, 0.0, 0.0), (0.053, 0.053, 0.053)),
        ((0.0, 0.098, 0.0), (0.032, 0.13, 0.032)),
        ((0.096, 0.0, 0.0), (0.13, 0.034, 0.034)),
        ((0.101, 0.101, 0.0), (0.13, 0.13, 0.029)),
    ]
    mesh = boxes_union_mesh(boxes)
    mesh.vertices = Rotation.random(random_state=np.random.default_rng(13)).apply(mesh.vertices)
    stl, project = tmp_path / "plate.stl", tmp_path / "plate.mrcast"
    mesh.export(stl, file_type="stl")
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4.5"]) == cli.EXIT_OK
    capsys.readouterr()
    args = ["hot-spots", str(project), "--convergence", "--riser-zone", "3"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    out = captured.out.splitlines()
    assert any(line.startswith("result: no difference found") for line in out)
    assert any("route 4 -> 1 -> 3 at h, 4 -> 3 at h/2 (zone numbers at h)" in line for line in out)
    assert out[-1] == "route result: not converged: the feeding depends on the grid (zones: 4)"
    last = _warning_lines(captured.err)[-1]
    assert "zone 4: largest deficit " in last
    assert _warning_total(captured.out) == len(_warning_lines(captured.err))


def test_routes_that_cannot_be_compared_are_said_so(capsys: pytest.CaptureFixture[str]) -> None:
    result = FeedingRouteComparison(
        riser_zones=(3,), fine=None, routes=(), unmatched_zones=(), not_compared="reason"
    )
    _print_route_comparison(result, sys.stdout, confirmed=True)
    assert capsys.readouterr().out == "route result: not compared: reason\n"
    result = dataclasses.replace(
        result, not_compared=None, unmatched_zones=(2,), unmatched_fine_zones=(5,)
    )
    _print_route_comparison(result, sys.stdout, confirmed=True)
    assert capsys.readouterr().out.splitlines() == [
        "unmatched route: zone 2 at h has no counterpart at h/2",
        "unmatched route: zone 5 at h/2 has no counterpart at h",
        "route result: not fully checked: see the lines above",
    ]


def test_both_riser_zones_leave_no_route(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["hot-spots", str(dumbbell), "--riser-zone", "1", "--riser-zone", "2"])
    out = capsys.readouterr().out.splitlines()
    assert code == cli.EXIT_OK
    assert out[out.index("feeding routes: riser zones 1, 2") + 1] == "unfed zones: none"


@pytest.mark.parametrize("zone", ["0", "3", "-1"])
def test_riser_zone_outside_the_zones_is_a_usage_error(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], zone: str
) -> None:
    code = cli.main(["hot-spots", str(dumbbell), "--riser-zone", zone, "--convergence"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_USAGE
    assert f"riser zone {zone} is not a zone label of the analysis (1 to 2)" in captured.err
    assert captured.out == ""  # checked before any output and before the convergence run


def test_riser_zone_must_be_a_whole_number(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["hot-spots", str(dumbbell), "--riser-zone", "x"])
    assert raised.value.code == cli.EXIT_USAGE
    assert "not a whole number" in capsys.readouterr().err


def test_calculation_error_of_the_routes_is_a_failure_not_a_usage_error(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("calculation went wrong")

    monkeypatch.setattr("mrfoundry.app.feeding_zone_extras_job.feeding_routes", fail)
    code = cli.main(["hot-spots", str(dumbbell), "--riser-zone", "1"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert "calculation went wrong" in captured.err
    assert captured.out == ""


def _shown_positions(line: str) -> list[tuple[str, ...]]:
    """The positions in one output line, each as its three texts."""
    return [
        tuple(found.split(", ")) for found in re.findall(r"\(([^()]*, [^()]*, [^()]*)\) mm", line)
    ]


def _assert_near(texts: tuple[str, ...], position_m: tuple[float, ...], spacing_mm: float) -> None:
    for text, coordinate_m in zip(texts, position_m, strict=True):
        assert abs(float(text) - coordinate_m * 1000.0) <= spacing_mm / 2


@pytest.mark.parametrize(
    ("boxes", "spacing_mm"), [(FAR_DUMBBELL, 2.5), (TWO_BOXES, 0.5)], ids=["dumbbell", "two boxes"]
)
def test_positions_far_from_the_origin_are_fine_enough_for_the_spacing(
    boxes: list,  # type: ignore[type-arg]
    spacing_mm: float,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The examples of issue #1942: four significant digits were up to 5 mm off at 12 m.

    The expected values come from the analysis, not from literals: some centers lie on a
    rounding tie, where the float32 coordinates of the STL file decide the last digit.
    """
    project = _project(tmp_path, boxes, "far", spacing_mm=str(spacing_mm))
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--convergence"]) == cli.EXIT_OK
    lines = capsys.readouterr().out.splitlines()

    loaded = load_project(project)
    field = load_distance_field(loaded, loaded.project.analyses[-1])
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    zones = analyze_hot_spots(field, mesh).zones
    shown = [_shown_positions(line)[0] for line in lines if line.startswith("zone ")]
    assert len(shown) == len(zones) == 2
    for texts, zone in zip(shown, zones, strict=True):
        _assert_near(texts, zone.position_m, spacing_mm)
        # the text of the layer through the hot spot in the Distance field panel
        assert texts == tuple(
            format_position_mm(
                float(field.grid.centers_m(axis)[zone.index[axis]]), field.grid.spacing_m[axis]
            )
            for axis in range(3)
        )
    assert shown[0][0] != shown[1][0]

    study = ShownAnalysis.from_record(loaded.project.analyses[-1], field)
    result = run_hot_spot_convergence(study, mesh, None, lambda _stage: None)
    matches = result.comparison.matches
    fine_spacing_m = result.fine.field.grid.spacing_m
    match_lines = [line for line in lines if line.startswith("match: ")]
    assert len(match_lines) == len(matches) == 2
    for line, match in zip(match_lines, matches, strict=True):
        coarse, fine = _shown_positions(line)
        _assert_near(coarse, match.coarse_position_m, spacing_mm)
        _assert_near(fine, match.fine_position_m, spacing_mm / 2)
        # rounded for the spacing at h/2, not for the one at h
        assert fine == tuple(map(format_position_mm, match.fine_position_m, fine_spacing_m))


def test_unmatched_positions_use_the_spacing_of_their_own_grid() -> None:
    def study(spacing_m: float) -> SimpleNamespace:
        grid = SimpleNamespace(spacing_m=(spacing_m,) * 3)
        return SimpleNamespace(field=SimpleNamespace(grid=grid))

    def spot(grid: str) -> SimpleNamespace:
        position_m = (12.02126, 0.0, 0.0)
        return SimpleNamespace(grid=grid, zone=1, position_m=position_m, inscribed_radius_m=0.02)

    comparison = SimpleNamespace(
        coarse_count=1,
        fine_count=1,
        matches=(),
        unmatched_coarse=(spot("coarse"),),
        unmatched_fine=(spot("fine"),),
        max_shift_m=None,
        necks=(),
        hot_spots_agree=False,
        necks_agree=True,
        agrees=False,
    )
    result = SimpleNamespace(
        comparison=comparison,
        study=SimpleNamespace(coarse=study(0.002), fine=study(0.001)),
        fine=SimpleNamespace(warnings=()),
        warnings=(),
        grid_warnings=((), ()),
    )
    out = io.StringIO()
    _print_convergence(result, out)  # type: ignore[arg-type]
    assert [line for line in out.getvalue().splitlines() if line.startswith("unmatched")] == [
        "unmatched: zone 1 at h: position (12021, 0, 0) mm, r = 20 mm",
        "unmatched: zone 1 at h/2: position (12021.3, 0, 0) mm, r = 20 mm",
    ]


def _printed_convergence(coarse: HotSpotAnalysis, fine: HotSpotAnalysis) -> list[str]:
    study = SimpleNamespace(coarse=coarse, fine=fine)
    result = SimpleNamespace(
        comparison=compare_hot_spots(coarse, fine),
        study=study,
        fine=fine,
        is_confirmed=True,
        grid_warnings=((), ()),
        doubtful_warnings=(),
    )
    out = io.StringIO()
    _print_convergence(result, out)  # type: ignore[arg-type]
    return [line for line in out.getvalue().splitlines() if "neck" in line]


def test_a_neck_on_one_grid_only_is_printed_as_not_converged() -> None:
    mesh = boxes_union_mesh(DUMBBELL)
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    coarse, fine = (
        find_hot_spots(distance_field_m(generate_voxel_grid(surface, h))) for h in (0.004, 0.002)
    )
    assert _printed_convergence(dataclasses.replace(coarse, connections=()), fine) == [
        "neck match: zones 1-2 at h = zones 1-2 at h/2: radius - -> 4 mm, widest way 0 -> 4 mm, "
        "its change 4 mm (joined on one grid only)",
        "result: not converged: the necks depend on the grid",
    ]


def test_necks_without_a_known_uncertainty_are_said_to_be_unchecked() -> None:
    mesh = boxes_union_mesh(DUMBBELL)
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    # Bare grids: their distances are measured to voxel centers.
    coarse, fine = (
        find_hot_spots(distance_field_m(generate_voxel_grid(surface, h).grid))
        for h in (0.004, 0.002)
    )
    neck_line, verdict = _printed_convergence(coarse, fine)
    assert neck_line.endswith("(no limit known, not checked)")
    assert verdict.startswith("result: converged: ")
    assert verdict.endswith("; not checked: the radius of 1 of 1 necks (no limit is known)")
    resolved = find_hot_spots(distance_field_m(generate_voxel_grid(surface, 0.002))).connections[0]
    assert _uncertainty(resolved) == (
        "(the true radius can be up to 0.3944 mm smaller or 1.732 mm larger because of the voxel "
        "grid)"
    )
    assert _uncertainty(coarse.connections[0]) == (
        "(uncertainty not known: the distances were not measured to the surface)"
    )
    assert _radius_uncertainty(coarse.field) == (
        "uncertainty of r not known: the distances were not measured to the surface"
    )


def test_the_limit_of_the_radii_holds_for_a_plate_with_an_even_number_of_voxels(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 40 mm on 10 mm voxels: the centers next to the middle are 15 mm from the surface, and the
    # largest sphere has a radius of 20 mm.
    project = _project(tmp_path, [((0.0, 0.0, 0.0), (0.04, 0.12, 0.12))], "plate", spacing_mm="10")
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert " r = 15 mm" in out
    # Half of sqrt(3) * 10 mm.
    assert (
        "radii: the largest sphere at a zone can have a radius up to 8.66 mm larger than r "
        "because of the voxel grid" in out
    )


def test_a_neck_beside_a_wider_way_prints_that_way() -> None:
    neck = NeckComparison(
        coarse_zones=(1, 4),
        fine_zones=(1, 3),
        coarse_radius_m=0.002,
        fine_radius_m=None,
        coarse_way_m=0.0035,
        fine_way_m=0.00475,
        coarse_range_m=(0.0, 0.008),
        fine_range_m=(0.004, 0.007),
        limit_m=0.005,
    )
    assert _neck_comparison_line(neck) == (
        "neck match: zones 1-4 at h = zones 1-3 at h/2: radius 2 -> - mm, "
        "widest way 3.5 -> 4.75 mm, its change 1.25 mm (limit 5 mm), "
        "true radius 0 to 8 mm by the grid at h, 4 to 7 mm at h/2"
    )


def test_many_zones_with_a_thick_part_print_one_warning_and_a_value_each(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lefts = [0.01 + 0.05 * n for n in range(5)]
    bosses = [((x, 0.013, 0.0), (x + 0.024, 0.037, 0.024)) for x in lefts]
    boxes = [((0.0, 0.0, 0.0), (0.25, 0.05, 0.006)), *bosses]
    project = _project(tmp_path, boxes, "bosses", spacing_mm="2")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    zones = [line for line in out.splitlines() if line.startswith("zone ")]
    assert len(zones) == 5
    assert all(", M thick part = " in line for line in zones)
    assert err.count("the thick part alone") == 1
    assert "the moduli of 5 zones (1, 2, 3, 4, 5) include" in err
    # The cube of 24 mm without the strip where the plate joins it, by hand.
    exact_mm = 24**3 / (6 * 24**2 - 4 * 24 * 6)
    values = [float(line.split("M thick part = ")[1].split(" mm")[0]) for line in zones]
    assert values == pytest.approx([exact_mm] * 5, rel=0.02)


def test_a_zone_with_a_lost_wall_has_the_modulus_for_a_riser_beside_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #2528: a block of 60 mm with a fin of 4 mm that has no voxel. V/A counts the fin, and a
    # riser sized from it would freeze before the block.
    block = ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06))
    # The block is far thicker than V/A says with the long fin, and still there is one advice.
    quantity = "M for a riser >= "
    for fin_m in (0.02, 0.15):
        fin = ((0.06, 0.028, 0.0), (0.06 + fin_m, 0.032, 0.06))
        project = _project(tmp_path, [block, fin], f"fin{fin_m}", spacing_mm="10")
        capsys.readouterr()
        assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
        out, err = capsys.readouterr()
        [zone] = [line for line in out.splitlines() if line.startswith("zone 1: ")]
        modulus = float(zone.split(", M = ")[1].split(" mm")[0])
        assert f" mm, {quantity}" in zone.split(", M = ")[1]
        riser = float(zone.split(quantity)[1].split(" mm")[0])
        # By hand: the block without its fin, and both together.
        volume, area = 60.0**3, 6 * 60.0**2 - 4 * 60
        fin_mm = 1e3 * fin_m
        both = (volume + 4 * 60 * fin_mm) / (area + 2 * 64 * fin_mm + 4 * 60)
        assert modulus == pytest.approx(both, rel=0.01)
        assert riser > max(modulus, 0.95 * volume / area)
        assert "warning: size a riser for " in err
        assert "M thick part" not in zone


def test_one_zone_with_a_lost_wall_has_one_number_for_a_riser(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The casting and its only zone warn: the first names no number, so they cannot disagree.
    boxes = [
        ((0.0, 0.0, 0.0), (0.08, 0.08, 0.08)),
        ((0.08, 0.025, 0.025), (0.13, 0.055, 0.055)),
        ((0.025, 0.0285, 0.08), (0.055, 0.0315, 0.2)),
        ((0.08, 0.0385, 0.055), (0.13, 0.0415, 0.2)),
    ]
    project = _project(tmp_path, boxes, "one", spacing_mm="10")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    assert "zones: 1" in out
    assert err.count("warning: size no riser from the modulus of the casting: ") == 1
    assert err.count("warning: size a riser for the casting from ") == 1


def test_a_zone_whose_modulus_for_a_riser_the_grid_cannot_tell_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    boxes = [((0.0, 0.0, 0.0), (0.06, 0.06, 0.06))]
    for y in (0.0085, 0.0185, 0.0285, 0.0385):
        boxes += [
            ((0.06, y, 0.0), (0.16, y + 0.003, 0.06)),
            ((-0.1, y, 0.0), (0.0, y + 0.003, 0.06)),
        ]
    project = _project(tmp_path, boxes, "ribs", spacing_mm="10")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    [zone] = [line for line in out.splitlines() if line.startswith("zone 1: ")]
    assert " mm, M not for a riser (see the warning), A cooling = " in zone
    assert "M thick part" not in zone
    assert "warning: size no riser for the casting on this voxel grid, " in err
    assert "size it from the thick part's modulus" not in err


def _trays(count: int) -> _Boxes:
    """Separate trays of 160 mm with four equal bosses each: the walls go to one of them."""
    boxes: _Boxes = []
    for x in (0.165 * n for n in range(count)):
        boxes += [
            ((x, 0.0, 0.0), (x + 0.16, 0.16, 0.006)),
            ((x, 0.0, 0.0), (x + 0.006, 0.16, 0.05)),
            ((x + 0.154, 0.0, 0.0), (x + 0.16, 0.16, 0.05)),
            ((x, 0.0, 0.0), (x + 0.16, 0.006, 0.05)),
            ((x, 0.154, 0.0), (x + 0.16, 0.16, 0.05)),
        ]
        for u, v in itertools.product((0.02, 0.12), repeat=2):
            boxes.append(((x + u, v, 0.0), (x + u + 0.02, v + 0.02, 0.036)))
    return boxes


def test_many_zones_with_undecided_metal_print_the_share_and_the_other_zones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, _trays(5), "trays", spacing_mm="3")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--convergence"]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    pattern = r"zone (\d+)\D.*V undecided = (\d+) % \(could be in: ([\d, ]+)\), A cooling"
    at_h = [m for line in out.splitlines() if (m := re.match(pattern, line))]
    pattern = r"undecided: zone (\d+) at h/2: (\d+) % of V \(could be in: ([\d, ]+)\)"
    at_h_half = [m for line in out.splitlines() if (m := re.fullmatch(pattern, line))]
    for found in (at_h, at_h_half):
        assert len(found) == 5
        for match in found:
            assert 50 < int(match[2]) < 100
            others = match[3].split(", ")
            assert len(others) == 3
            assert match[1] not in others
    # One warning at h and one at h/2, not five each.
    assert err.count("could as well belong to") == 2


def test_an_undecided_share_just_above_the_limit_does_not_read_as_the_limit() -> None:
    assert undecided_percent_text(0.104) == "10.4"
    assert undecided_percent_text(0.243) == "24"


def test_undecided_lines_come_only_with_one_warning_for_all() -> None:
    own = SimpleNamespace(quantity=HOT_SPOT_UNDECIDED_VOLUME_QUANTITY, value=0.24)
    one = SimpleNamespace(quantity=HOT_SPOT_UNDECIDED_ZONES_QUANTITY, value=0.24)
    spots = (SimpleNamespace(zone=3, warnings=(own,), undecided_with=(1, 2)),)
    separate = SimpleNamespace(hot_spots=spots, warnings=(own,))
    assert _undecided_lines(separate) == []  # type: ignore[arg-type]
    collected = SimpleNamespace(hot_spots=spots, warnings=(one,))
    assert _undecided_lines(collected) == [  # type: ignore[arg-type]
        "undecided: zone 3 at h/2: 24 % of V (could be in: 1, 2)"
    ]


@pytest.mark.parametrize(
    ("spacing_mm", "result", "grids", "see"),
    [
        (
            "2.8",
            "result: not converged: the hot spots depend on the grid",
            "grid at h/2 joins",
            "warning",
        ),
        (
            "1.4",
            "result: no difference found, but not confirmed",
            "grids at h and h/2 join",
            "warnings",
        ),
    ],
)
def test_a_result_about_joined_bodies_says_so(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    spacing_mm: str,
    result: str,
    grids: str,
    see: str,
) -> None:
    # Issue #2950: two separate cubes of 40 mm, 0.3 mm apart.
    boxes = (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.0403, 0.0, 0.0), (0.0803, 0.04, 0.04)))
    model, project = tmp_path / "gap.stl", tmp_path / "gap.mrcast"
    boxes_union_mesh(boxes).export(model)
    assert cli.main(["import", str(model), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", spacing_mm]) == cli.EXIT_OK
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--convergence"]) == cli.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    (verdict,) = (i for i, line in enumerate(lines) if line.startswith("result: "))
    assert lines[verdict].startswith(result)
    assert lines[verdict + 1] == (
        f"result note: the {grids} separate bodies that have a gap between them in the model, so "
        "this result is about the joined shape; close the gap in CAD or resolve it with the voxel "
        f"grid (see the {see} about the bodies)"
    )


def test_fields_that_do_not_measure_the_same_are_not_called_converged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from mrfoundry.analysis.edt_field import DistanceReference
    from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
    from mrfoundry.app.cli_hot_spots import _print_convergence
    from mrfoundry.geometry import t0

    result = hot_spot_convergence(t0.cube(0.06).mesh, 0.005)
    assert result.is_confirmed
    fine = result.study.fine
    (other,) = set(DistanceReference) - {fine.field.reference}
    field = dataclasses.replace(fine.field, reference=other)
    study = dataclasses.replace(result.study, fine=dataclasses.replace(fine, field=field))
    _print_convergence(dataclasses.replace(result, study=study), sys.stdout)
    assert (
        "result: no difference found, but not confirmed, because of the warning that the two "
        "fields are not measured to the same thing: every hot spot"
    ) in capsys.readouterr().out


def test_grids_that_agree_but_warn_are_not_called_converged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #2208: a T junction next to a boss is missing on both grids. Only the grid at h/2 warns
    # about a maximum that it does not resolve.
    boxes = (
        ((0.0, 0.0, 0.0), (0.3, 0.06, 0.02)),
        ((0.0, 0.0, -0.01), (0.04, 0.06, 0.03)),
        ((0.19, 0.0, 0.0), (0.21, 0.06, 0.1)),
    )
    model, project = tmp_path / "junction.stl", tmp_path / "junction.mrcast"
    boxes_union_mesh(boxes).export(model)
    assert cli.main(["import", str(model), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "5"]) == cli.EXIT_OK
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--convergence"]) == cli.EXIT_OK
    printed = capsys.readouterr()
    assert "hot spots: 1 at h, 1 at h/2, 1 matched" in printed.out
    (verdict,) = (line for line in printed.out.splitlines() if line.startswith("result: "))
    assert verdict.startswith(
        "result: no difference found, but not confirmed, because of 1 warning about the grid at "
        "h/2: every hot spot has a counterpart"
    )
    assert "warning: at h/2: the zone of hot spot 1 holds 1 maximum with a" in printed.err
    assert "; it may be a separate hot spot that the grid does not resolve: " in printed.err


_AT_H = " (the grid at h has "


@pytest.mark.parametrize(
    ("spacing_mm", "at_h", "at_half", "counted"),
    [("2", True, None, None), ("4", False, True, "1 warning)"), ("6", False, False, None)],
    ids=["both grids", "only h/2", "neither grid"],
)
def test_a_warning_about_the_estimate_alone_is_not_repeated_for_the_finer_grid(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    spacing_mm: str,
    at_h: bool,
    at_half: bool | None,
    counted: str | None,
) -> None:
    # Issue #3248: a block and a pin of 10 x 10 mm, too low to count as its wall. The flags say
    # whether the warning about that place ends with "only the estimate is concerned" (None: it is
    # not listed), and the last value how the result counts the warnings at h.
    pinned = [
        ((0.0, 0.0, 0.0), (0.1, 0.06, 0.04)),
        ((0.03, 0.02, 0.04), (0.04, 0.03, 0.0454)),
    ]
    project = _project(tmp_path, pinned, "pinned", spacing_mm=spacing_mm)
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--convergence"]) == cli.EXIT_OK
    printed = capsys.readouterr()
    warnings = [line for line in printed.err.splitlines() if line.startswith("warning: ")]
    assert f"warnings: {len(warnings)}" in printed.out.splitlines()
    places = [line for line in warnings if "the metal is only about 10 mm thick" in line]
    fine = [line for line in places if line.startswith("warning: at h/2: ")]
    (coarse,) = (line for line in places if line not in fine)
    assert coarse.endswith(PLACE_RESOLVED) is at_h
    assert [line.endswith(PLACE_RESOLVED) for line in fine] == (
        [] if at_half is None else [at_half]
    )
    (verdict,) = (line for line in printed.out.splitlines() if line.startswith("result: "))
    # The result itself does not depend on what is listed.
    assert verdict.startswith("result: converged") is (at_half is not False)
    assert verdict.partition(_AT_H)[2] == (counted or "")


def test_a_pin_that_only_the_finer_grid_resolves_is_listed_next_to_a_repeated_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A block with a slot from below and one across it from above, so that 10 mm of metal are left
    # where they cross, and a low pin of 6 x 6 mm on top: 3 voxels across the pin at h, 6 at h/2.
    pinned = [
        ((0.0, 0.0, 0.0), (0.1, 0.049, 0.02)),
        ((0.0, 0.051, 0.0), (0.1, 0.1, 0.02)),
        ((0.0, 0.0, 0.02), (0.1, 0.1, 0.03)),
        ((0.0, 0.0, 0.03), (0.049, 0.1, 0.06)),
        ((0.051, 0.0, 0.03), (0.1, 0.1, 0.06)),
        ((0.017, 0.027, 0.06), (0.023, 0.033, 0.0633)),
    ]
    project = _project(tmp_path, pinned, "pinned", spacing_mm="2")
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--convergence"]) == cli.EXIT_OK
    lines = capsys.readouterr().err.splitlines()
    places = [
        (line.startswith("warning: at h/2: "), found[1], line.endswith(PLACE_RESOLVED))
        for line in lines
        if (found := re.search(r"the metal is only about (\S+) mm thick", line))
    ]
    assert places == [(False, "10", True), (False, "6", False), (True, "6", True)]
