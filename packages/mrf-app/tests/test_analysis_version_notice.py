"""A stored distance field of an older analysis version is flagged where it is used (#2579).

The repo file ``v2_with_analysis.mrcast`` holds a field of version 4 of the analysis; its hot
spot radius of 13.33 mm is measured to voxel centers and not to the surface of the casting.
"""

import io
import shutil
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.analysis.distance_analysis import (
    ANALYSIS_NAME,
    ANALYSIS_VERSION,
    OLDEST_CURRENT_FIELD_VERSION,
)
from mrfoundry.app import cli, cli_analysis
from mrfoundry.app.analysis_version_text import (
    OLD_DISTANCE_ANALYSIS_QUANTITY,
    old_distance_analysis_warnings,
    outdated_analysis_version,
)
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.mesh import GRID_CHECKS_VERSION
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.field_panel import FieldPanel

OLD_FILE = Path(__file__).parents[2] / "mrf-project/tests/data/v2_with_analysis.mrcast"
OLD = "4"
NEWER = str(int(ANALYSIS_VERSION) + 1)
NOTE = f"computed with an older distance analysis (v{OLD}, current v{ANALYSIS_VERSION})"


def _record(version: str) -> AnalysisRecord:
    return AnalysisRecord(
        name=ANALYSIS_NAME,
        version=version,
        created_at=datetime(2026, 12, 8, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3], "generation": {"checks_version": GRID_CHECKS_VERSION}},
        spacing_m=(0.01, 0.01, 0.01),
        max_distance_m=0.05,
        min_voxels_across_wall=4.0,
    )


def test_only_an_older_version_is_reported() -> None:
    assert outdated_analysis_version(_record(OLD)) == OLD
    (warning,) = old_distance_analysis_warnings(_record(OLD))
    assert warning.quantity == OLD_DISTANCE_ANALYSIS_QUANTITY
    assert (warning.value, warning.valid_min) == (float(OLD), float(ANALYSIS_VERSION))
    for fine in (
        _record(OLDEST_CURRENT_FIELD_VERSION),
        _record(ANALYSIS_VERSION),
        _record(NEWER),
        _record("x"),
        _record("-" + "9" * 400),
        None,
    ):
        assert outdated_analysis_version(fine) is None
        assert old_distance_analysis_warnings(fine) == ()


@pytest.mark.parametrize("version", [OLD, OLDEST_CURRENT_FIELD_VERSION, ANALYSIS_VERSION])
def test_the_command_line_prints_the_note(version: str) -> None:
    out = io.StringIO()
    cli_analysis._print_analysis(_record(version), out, "  ")
    line = f"  analysis note: {NOTE}; run the analysis again (mrf analyze)\n"
    assert (line in out.getvalue()) == (version == OLD)
    assert ("analysis note" in out.getvalue()) == (version == OLD)


def test_hot_spots_of_an_old_field_warn_and_change_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "old.mrcast"
    shutil.copyfile(OLD_FILE, path)
    before = path.read_bytes()
    assert load_project(path).project.analyses[-1].is_older_than(ANALYSIS_VERSION)

    assert cli.main(["hot-spots", str(path)]) == 0
    old = capsys.readouterr()
    assert old.err.count("stored by an older distance analysis") == 1
    assert "13.33 mm" in old.out  # the stored field is used as it is
    assert path.read_bytes() == before

    assert cli.main(["analyze", str(path), "--spacing-mm", "8", "--thinnest-wall-mm", "20"]) == 0
    capsys.readouterr()
    assert cli.main(["hot-spots", str(path)]) == 0
    new = capsys.readouterr()
    assert "older distance analysis" not in new.err
    assert "13.33 mm" not in new.out


def test_the_report_has_the_note() -> None:
    loaded = load_project(OLD_FILE)
    stored = loaded.project.analyses[-1].version
    report = render_loaded_report_html(loaded, "0" * 64, "html")
    assert (
        f"<th>Analysis note</th><td>computed with an older distance analysis (v{stored}, "
        f"current v{ANALYSIS_VERSION}); run the analysis again</td>"
    ) in report


def test_the_report_has_no_note_for_the_oldest_version_with_the_same_field() -> None:
    """Version 7 changed the maximum distance and not the field (issue #1068)."""
    loaded = load_project(OLD_FILE)
    record = loaded.project.analyses[-1].model_copy(
        update={"version": OLDEST_CURRENT_FIELD_VERSION}
    )
    project = loaded.project.model_copy(update={"analyses": (record,)})
    report = render_loaded_report_html(replace(loaded, project=project), "0" * 64, "html")
    assert "older distance analysis" not in report


def test_the_value_at_a_voxel_center_stands_beside_the_maximum_distance() -> None:
    searched = _record(ANALYSIS_VERSION).model_copy(update={"sampled_max_distance_m": 0.045})
    for record, line in (
        (_record(OLDEST_CURRENT_FIELD_VERSION), "max distance: 50 mm\n"),
        (searched, "max distance: 50 mm (at a voxel center: 45 mm)\n"),
    ):
        out = io.StringIO()
        cli_analysis._print_analysis(record, out, "")
        assert line in out.getvalue()
        assert "r/1 = 50 mm (plate)" in out.getvalue()


@pytest.fixture
def polish(qapp: "QApplication") -> Iterator[None]:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


def _panel(version: str, sampled_max_distance_m: float | None = None) -> "FieldPanel":
    import numpy as np

    from mrfoundry.analysis.edt_field import distance_field_m
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.mesh import VoxelGrid

    record = _record(version).model_copy(update={"sampled_max_distance_m": sampled_max_distance_m})
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    panel = FieldPanel()
    panel.set_result(ShownAnalysis.from_record(record, distance_field_m(grid)))
    return panel


def _field_info(version: str, sampled_max_distance_m: float | None = None) -> str:
    return _panel(version, sampled_max_distance_m).info_text()


@pytest.mark.gui
def test_the_field_panel_has_the_note(qapp: "QApplication") -> None:
    assert f"C{NOTE[1:]}; run the analysis again." in _field_info(OLD)
    assert "older distance analysis" not in _field_info(ANALYSIS_VERSION)
    assert "older distance analysis" not in _field_info(OLDEST_CURRENT_FIELD_VERSION)


@pytest.mark.gui
def test_the_field_panel_shows_the_value_at_a_voxel_center(qapp: "QApplication") -> None:
    assert "Maximum distance: 50 mm\n" in _field_info(OLDEST_CURRENT_FIELD_VERSION)
    text = _field_info(ANALYSIS_VERSION, 0.045)
    assert "Maximum distance: 50 mm (at a voxel center: 45 mm)\n" in text


@pytest.mark.gui
def test_the_texts_are_translated(qapp: "QApplication", polish: None) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    versions = f"(v{OLD}, obecnie v{ANALYSIS_VERSION})"
    assert f"Obliczono starszą wersją analizy odległości {versions}" in _field_info(OLD)
    (warning,) = old_distance_analysis_warnings(_record(OLD))
    text = FieldPanel().warning_message(warning)
    assert f"starsza wersja analizy odległości {versions}" in text


@pytest.mark.gui
def test_the_warning_about_the_radius_is_translated(qapp: "QApplication", polish: None) -> None:
    from mrfoundry.analysis.inscribed_radius import INSCRIBED_RADIUS_ERROR_QUANTITY
    from mrfoundry.project import AnalysisWarning

    warning = AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity=INSCRIBED_RADIUS_ERROR_QUANTITY,
        value=0.005,
        valid_min=0.0,
        valid_max=0.001,
        unit="1",
    )
    panel = _panel(ANALYSIS_VERSION)
    error_mm = 0.005 * max(_record(ANALYSIS_VERSION).spacing_m) * 1e3
    assert panel.warning_message(warning) == (
        f"Największa odległość może być za mała o najwyżej {error_mm:.2g} mm "
        "(0.005 krawędzi woksela)."
    )
    from mrfoundry.app.field_panel import FieldPanel

    assert FieldPanel().warning_message(warning) == (
        "Największa odległość może być za mała o najwyżej 0.005 krawędzi woksela."
    )
