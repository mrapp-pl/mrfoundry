"""The report shows an estimated thinnest wall with the digits of the ``mrf`` command.

The report wrote ``80.9524 mm ± 32.7273 mm`` where the command and the window show
``81 mm ± 33 mm`` (issue #3076). Both now take the texts from :mod:`mrfoundry.report.digits`.
"""

import html
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.wall_text import format_with_uncertainty_mm
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    Project,
    Provenance,
    load_project,
    save_project,
)
from mrfoundry.report import digits, render_project_file

_NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
_MODEL = "input/part.stl"


def _box_stl() -> bytes:
    box = trimesh.creation.box(extents=(0.12, 0.08, 0.04))
    return cast("bytes", box.export(file_type="stl"))


def _project_file(
    folder: Path,
    wall_m: float,
    uncertainty_m: float | None,
    source: Literal["given", "estimated"] = "estimated",
) -> Path:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=_NOW,
        input_model=AnalysisInputRef(
            path=_MODEL, sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.003, 0.003, 0.003),
        max_distance_m=0.02,
        thinnest_wall_m=wall_m,
        thinnest_wall_source=source,
        thinnest_wall_uncertainty_m=uncertainty_m,
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
    )
    project = Project(
        name="p",
        created_at=_NOW,
        modified_at=_NOW,
        casting_model=CastingModelRef(path=_MODEL, original_units="mm", scale_to_m=1e-3),
        analyses=[record],
    )
    path = folder / "p.mrcast"
    save_project(project, path, {_MODEL: _box_stl()}, provenance=Provenance())
    return path


def _command_wall(output: str) -> str:
    """The wall in the line ``thinnest wall: 38 mm ± 6 mm (estimated ...`` of the command."""
    line = re.search(r"thinnest wall: (.+?) \((?:estimated|given)", output)
    assert line is not None, output
    return line.group(1)


def _info_wall(path: Path, capsys: pytest.CaptureFixture[str]) -> str:
    capsys.readouterr()
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    return _command_wall(capsys.readouterr().out)


def _report_cells(path: Path) -> tuple[str, str]:
    """The HTML of the thinnest wall in the analysis table and in "Assumptions"."""
    report = render_project_file(path)
    table = re.search(r"<th>Thinnest wall</th><td>(.*?)</td>", report)
    assumption = re.search(r"<td>Thinnest wall: given or estimated</td><td>(.*?)</td>", report)
    assert table is not None
    assert assumption is not None
    return table.group(1), assumption.group(1)


def _text(cell: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", cell))


@pytest.mark.parametrize(
    ("wall_m", "uncertainty_m", "shown"),
    [
        (0.0809524, 0.0327273, ("81 mm", "33 mm")),  # the figures of the issue
        (0.0384655, 0.0032, ("38.5 mm", "3.2 mm")),
        (0.0058, 0.00098, ("5.8 mm", "1.0 mm")),
        (0.2, 0.0961, ("200 mm", "100 mm")),
        (0.0425, 0.004, ("43 mm", "4 mm")),
        (0.04, 0.006, ("40 mm", "6 mm")),
    ],
)
def test_the_report_shows_the_estimated_wall_of_the_command(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    wall_m: float,
    uncertainty_m: float,
    shown: tuple[str, str],
) -> None:
    path = _project_file(tmp_path, wall_m, uncertainty_m)
    wall, uncertainty = shown
    assert _info_wall(path, capsys) == f"{wall} ± {uncertainty}"

    table, assumption = _report_cells(path)
    assert _text(table) == f"{wall} ± {uncertainty} (estimated, 10 voxels across)"
    assert _text(assumption) == f"estimated, uncertainty ± {uncertainty}"
    # The exact stored values stay in the attribute and the tooltip.
    wall_span = f'<span data-si="{wall_m!r} m" title="{wall_m!r} m">{wall}</span>'
    span = f'<span data-si="{uncertainty_m!r} m" title="{uncertainty_m!r} m">{uncertainty}</span>'
    assert table.startswith(f"{wall_span} ± {span} (")
    assert assumption.endswith(span)

    # The PDF report is made from this variant, with the exact values in parentheses.
    printed = render_project_file(path, for_print=True)
    exact_uncertainty = f"± {uncertainty} ({uncertainty_m!r} m)"
    assert f"{wall} ({wall_m!r} m) {exact_uncertainty} (estimated, " in printed
    assert f"estimated, uncertainty {exact_uncertainty}</td>" in printed


def test_the_report_shows_the_wall_that_mrf_analyze_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model, path = tmp_path / "block.stl", tmp_path / "block.mrcast"
    scaled = trimesh.creation.box(extents=(120.0, 80.0, 40.0))
    model.write_bytes(cast("bytes", scaled.export(file_type="stl")))
    assert cli.main(["import", str(model), "-o", str(path)]) == cli.EXIT_OK
    capsys.readouterr()
    assert cli.main(["analyze", str(path), "--spacing-mm", "7"]) == cli.EXIT_OK
    printed = _command_wall(capsys.readouterr().out)
    assert " ± " in printed

    (record,) = load_project(path).project.analyses
    table, assumption = _report_cells(path)
    assert _text(table).startswith(f"{printed} (estimated, ")
    assert _text(assumption) == f"estimated, uncertainty ± {printed.partition(' ± ')[2]}"
    assert f'data-si="{record.thinnest_wall_m!r} m"' in table
    assert f'data-si="{record.thinnest_wall_uncertainty_m!r} m"' in table


@pytest.mark.parametrize("source", ["given", "estimated"])
def test_a_wall_without_an_uncertainty_keeps_the_digits_of_the_report(
    tmp_path: Path, source: Literal["given", "estimated"]
) -> None:
    table, assumption = _report_cells(_project_file(tmp_path, 0.0809524, None, source))
    assert _text(table) == f"80.9524 mm ({source}, 10 voxels across)"
    assert _text(assumption) == source


def test_a_given_wall_is_never_rounded_to_an_uncertainty(tmp_path: Path) -> None:
    # The program stores no uncertainty for a given wall, but the format allows one.
    table, assumption = _report_cells(_project_file(tmp_path, 0.0809524, 0.0327273, "given"))
    assert _text(table) == "80.9524 mm ± 32.7273 mm (given, 10 voxels across)"
    assert _text(assumption) == "given"


def test_there_is_one_rounding_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(digits, "format_with_uncertainty_mm", lambda value, plus_minus: ("v", "u"))
    assert format_with_uncertainty_mm(0.04, 0.006) == ("v", "u")
