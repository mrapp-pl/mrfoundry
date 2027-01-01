"""A stored modulus computed with an older method version is flagged, a current one is not.

Checked in the shared helper, the project table, the field panel, ``mrf info`` and the report
the app writes. A record without a modulus (stored before it existed) gets no such notice.
"""

import io
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.analysis.modulus import (
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
)
from mrfoundry.app import cli_analysis
from mrfoundry.app.modulus_text import current_modulus_version, outdated_modulus_version
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    ModulusRecord,
    Project,
    Provenance,
    load_project,
    save_project,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_NOTICE = "older modulus method (v1, current v{current}); run the analysis again"
_OLD = "1"
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def _modulus(version: str) -> ModulusRecord:
    return ModulusRecord(
        method=MODULUS_METHOD,
        version=version,
        modulus_m=0.0125,
        volume_m3=1.2e-5,
        cooling_area_m2=0.00125,
        reference_volume_m3=1.2e-5,
    )


def _record(modulus: ModulusRecord | None) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="4",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.01, 0.01, 0.01),
        max_distance_m=0.05,
        thinnest_wall_m=0.1,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        modulus=modulus,
    )


def _notice() -> str:
    return _NOTICE.format(current=current_modulus_version())


# -- the helper -------------------------------------------------------------------------


def test_helper_reports_an_older_version_only() -> None:
    assert outdated_modulus_version(_modulus(_OLD)) == _OLD
    assert outdated_modulus_version(_modulus(MODULUS_METHOD_VERSION)) is None
    assert outdated_modulus_version(_modulus(str(int(MODULUS_METHOD_VERSION) + 1))) is None
    assert outdated_modulus_version(_modulus("x")) is None
    assert outdated_modulus_version(None) is None


# -- the command line -------------------------------------------------------------------


def _printed(record: AnalysisRecord) -> str:
    out = io.StringIO()
    cli_analysis._print_analysis(record, out, "  ")
    return out.getvalue()


def test_cli_prints_the_notice_for_an_older_version() -> None:
    text = _printed(_record(_modulus(_OLD)))
    line = f"  modulus note: computed with an {_notice()} (mrf analyze)"
    assert line in text
    assert text.index("  modulus: ") < text.index(line)


@pytest.mark.parametrize("modulus", [_modulus(MODULUS_METHOD_VERSION), None])
def test_cli_prints_no_notice_for_a_current_or_missing_modulus(
    modulus: ModulusRecord | None,
) -> None:
    assert "modulus note" not in _printed(_record(modulus))


# -- the report -------------------------------------------------------------------------


def _report(tmp_path: Path, modulus: ModulusRecord | None) -> str:
    project = Project(
        name="Part",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=1e-3),
        created_at=NOW,
        modified_at=NOW,
        analyses=[_record(modulus)],
    )
    path = tmp_path / "p.mrcast"
    save_project(
        project, path, {"input/part.stl": b"solid x\nendsolid x\n"}, provenance=Provenance()
    )
    return render_loaded_report_html(load_project(path), "0" * 64, "html")


def test_report_has_the_note_for_an_older_version(tmp_path: Path) -> None:
    report = _report(tmp_path, _modulus(_OLD))
    assert f"<th>Modulus note</th><td>computed with an {_notice()}</td>" in report


@pytest.mark.parametrize("modulus", [_modulus(MODULUS_METHOD_VERSION), None])
def test_report_has_no_note_for_a_current_or_missing_modulus(
    tmp_path: Path, modulus: ModulusRecord | None
) -> None:
    assert "Modulus note" not in _report(tmp_path, modulus)


# -- the desktop app --------------------------------------------------------------------


@pytest.fixture
def polish(qapp: "QApplication") -> Iterator[None]:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


@pytest.mark.gui
def test_project_table_flags_an_older_version(qapp: "QApplication") -> None:
    from mrfoundry.app.project_panel import ProjectPanel

    panel = ProjectPanel()
    old, current, missing = (
        _record(_modulus(_OLD)),
        _record(_modulus(MODULUS_METHOD_VERSION)),
        _record(None),
    )
    assert panel.modulus_cell_text(old).endswith("⚠")
    assert panel.modulus_tool_tip(old).endswith(f"\nComputed with an {_notice()}.")
    for fine in (current, missing):
        assert "⚠" not in panel.modulus_cell_text(fine)
        assert "older modulus method" not in panel.modulus_tool_tip(fine)


@pytest.mark.gui
def test_project_table_flags_a_modulus_that_is_not_for_a_riser(qapp: "QApplication") -> None:
    # Issue #2528: V/A counts walls that the grid does not resolve.
    from mrfoundry.app.project_panel import ProjectPanel

    warning = AnalysisWarning(
        code="low_confidence", message="walls", quantity=MODULUS_UNRESOLVED_WALLS_QUANTITY
    )
    record = _record(_modulus(MODULUS_METHOD_VERSION)).model_copy(update={"warnings": (warning,)})
    panel = ProjectPanel()
    assert panel.modulus_cell_text(record).endswith("⚠")
    assert "\nSize no riser from this modulus: " in panel.modulus_tool_tip(record)


@pytest.mark.gui
def test_field_panel_flags_an_older_version(qapp: "QApplication") -> None:
    import numpy as np

    from mrfoundry.analysis.edt_field import distance_field_m
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.mesh import VoxelGrid

    def info(modulus: ModulusRecord | None) -> str:
        record = _record(modulus)
        mask = np.zeros((3, 3, 3), dtype=bool)
        mask[1, 1, 1] = True
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
        panel = FieldPanel()
        panel.set_result(ShownAnalysis.from_record(record, distance_field_m(grid)))
        return panel.info_text()

    shown: Any = info(_modulus(_OLD))
    assert f"Computed with an {_notice()}." in shown
    assert "older modulus method" not in info(_modulus(MODULUS_METHOD_VERSION))
    assert "older modulus method" not in info(None)


@pytest.mark.gui
def test_the_notice_is_translated(qapp: "QApplication", polish: None) -> None:
    from mrfoundry.app.project_panel import ProjectPanel

    tip = ProjectPanel().modulus_tool_tip(_record(_modulus(_OLD)))
    assert f"Obliczono starszą metodą modułu (v1, obecnie v{current_modulus_version()})" in tip
