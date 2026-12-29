"""Numbers in the desktop app use the decimal separator of the UI language (plan item F3.5).

Polish shows ``12,5`` and English ``12.5``; the ``mrf`` command always prints a dot, also
while a Polish window is open in the same process.
"""

import io
import re
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.distance_analysis import BODY_GAP_QUANTITY
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.number_text import localize_number
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.fill_check import (
    THIN_SECTION_QUANTITY,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY
from mrfoundry.mesh.resolution import HIDDEN_SECTION_QUANTITY, VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    ModulusRecord,
    Project,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_WAIT_TIMEOUT_S = 120.0
_DOT_DECIMAL = re.compile(r"\d\.\d")
_COMMA_DECIMAL = re.compile(r"\d,\d")
_TIMES = " \u00d7 "
_EN_DASH = "\u2013"

# Figures chosen so that each shows a decimal: M = 12.5 mm, V = 12.35 cm3, A = 12.5 cm2.
_MODULUS = ModulusRecord(
    method=MODULUS_METHOD,
    version=MODULUS_METHOD_VERSION,
    modulus_m=0.0125,
    volume_m3=1.235e-5,
    cooling_area_m2=0.00125,
    reference_volume_m3=1.2e-5,
)


def _warning(
    quantity: str,
    value: float | None,
    valid_min: float | None = None,
    valid_max: float | None = None,
) -> AnalysisWarning:
    return AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity=quantity,
        value=value,
        valid_min=valid_min,
        valid_max=valid_max,
    )


# Every warning of the field panel that carries a number.
_WARNINGS = [
    _warning(VOXELS_ACROSS_WALL_QUANTITY, 3.25, valid_min=4.0),
    _warning("spacing_m", 0.0125),
    _warning(VOLUME_DEVIATION_QUANTITY, 0.125),
    _warning(UNRESOLVED_SURFACE_QUANTITY, 0.125),
    _warning(UNRESOLVED_GAP_QUANTITY, 0.125),
    _warning(THIN_SECTION_QUANTITY, 0.125),
    _warning(HIDDEN_SECTION_QUANTITY, 0.0125),
    _warning(NARROW_PLACE_QUANTITY, 0.0125),
    _warning(BODY_GAP_QUANTITY, None, valid_min=0.0125),
    _warning(MODULUS_VOLUME_DEVIATION_QUANTITY, 0.125, valid_max=0.025),
    _warning(MODULUS_UNATTRIBUTED_SURFACE_QUANTITY, 0.125),
    _warning(MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY, 0.125),
    _warning(MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY, 0.125),
    _warning(MODULUS_UNRESOLVED_WALLS_QUANTITY, 0.0125, valid_max=0.0105),
    _warning(MODULUS_CLOSED_GAPS_QUANTITY, 0.0125, valid_max=0.0105),
    _warning(MODULUS_CONTACT_GAPS_QUANTITY, 0.0105, valid_min=0.0125),
]


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "3",
        "created_at": datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        "input_model": AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        "grid": {"shape": [3, 3, 3]},
        "spacing_m": (0.0125, 0.0125, 0.0135),
        "max_distance_m": 0.0125,
        "thinnest_wall_m": 0.0384655,
        "thinnest_wall_uncertainty_m": 0.0032,
        "thinnest_wall_source": "estimated",
        "voxels_across_thinnest_wall": 12.5,
        "min_voxels_across_wall": 4.0,
        "timings_s": {"distance_field": 1.25},
        "modulus": _MODULUS,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _shown(record: AnalysisRecord) -> ShownAnalysis:
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    return ShownAnalysis.from_record(record, distance_field_m(grid))


def _project(*records: AnalysisRecord) -> Project:
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    return Project(name="housing", created_at=now, modified_at=now, analyses=list(records))


def _write_cube_stl(path: Path, edge: float) -> Path:
    """Write a closed cube with edges of ``edge`` file units, corner at the origin."""
    import trimesh

    cube = trimesh.creation.box(extents=(edge, edge, edge))
    cube.apply_translation((edge / 2, edge / 2, edge / 2))
    cube.export(path, file_type="stl")
    return path


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="pl", view_3d=False)
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    # Translators are installed application-wide: leave the next test in English.
    main_window.set_language("en")
    main_window.project_panel.set_project(None, None)
    dispose_window(qapp, main_window)


def _wait_for_analysis(qapp: "QApplication", window: "MainWindow") -> None:
    import time

    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()  # automatic resolution, without the dialog of Analyze
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not finished:
        assert time.monotonic() < deadline, "the analysis did not finish"
        qapp.processEvents()
        time.sleep(0.01)
    assert finished == [True]


def _finish_job(qapp: "QApplication", window: "MainWindow") -> None:
    """Process events until the window's background job (here the model import) has ended."""
    import time

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(0.01)


def _visible_texts(window: "MainWindow") -> list[str]:
    """Every text of the window that shows numbers: panels, table, tool tips, status bar."""
    texts = [
        window.statusBar().currentMessage(),
        window.status_text(),
        window.model_panel.info_text(),
        window.field_panel.position_text(),
        window.field_panel.info_text(),
        window.field_panel.warnings_text(),
    ]
    tree = window.project_panel.analyses_list
    for row in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(row)
        assert item is not None
        for column in range(tree.columnCount()):
            texts += [item.text(column), item.toolTip(column)]
    return texts


def _assert_decimals(texts: list[str], separator: str) -> None:
    wrong = _DOT_DECIMAL if separator == "," else _COMMA_DECIMAL
    right = _COMMA_DECIMAL if separator == "," else _DOT_DECIMAL
    for text in texts:
        assert not wrong.search(text), f"wrong decimal separator in {text!r}"
    assert any(right.search(text) for text in texts)


@pytest.mark.parametrize(
    ("text", "decimal_point", "expected"),
    [
        ("12.5", ",", "12,5"),
        ("+20.5", ",", "+20,5"),
        ("-0.4", ",", "-0,4"),
        ("1.2e-05", ",", "1,2e-05"),
        ("38", ",", "38"),
        ("12.5", ".", "12.5"),
    ],
)
def test_localize_number_changes_only_the_decimal_separator(
    text: str, decimal_point: str, expected: str
) -> None:
    assert localize_number(text, decimal_point) == expected
    assert localize_number(text) == text  # a dot by default, as the CLI prints


def test_the_decimal_separator_follows_the_language() -> None:
    from mrfoundry.app.languages import language_decimal_point

    assert language_decimal_point("pl") == ","
    assert language_decimal_point("en") == "."
    with pytest.raises(ValueError, match="unsupported language"):
        language_decimal_point("de")


@pytest.mark.gui
def test_the_panels_show_polish_and_english_decimals(window: "MainWindow") -> None:
    window.field_panel.set_result(_shown(_record()))
    window.project_panel.set_project(_project(_record()), None)

    field_info = window.field_panel.info_text()
    assert _TIMES.join(["12,5", "12,5", "13,5 mm"]) in field_info  # voxel spacing
    assert ": 12,5 mm (V = 12,35 cm³, A = 12,5 cm²)" in field_info  # modulus
    assert "38,5 mm ± 3,2 mm" in field_info  # thinnest wall
    row = window.project_panel.analyses_list.topLevelItem(0)
    assert row is not None
    assert [row.text(column) for column in (1, 2, 3)] == [
        f"12,5{_EN_DASH}13,5",
        "38,5 ± 3,2",
        "12,5",
    ]
    _assert_decimals(_visible_texts(window), ",")

    window.set_language("en")
    field_info = window.field_panel.info_text()
    assert "Voxel spacing: 12.5 × 12.5 × 13.5 mm" in field_info  # noqa: RUF001
    assert "Solidification modulus: 12.5 mm (V = 12.35 cm³, A = 12.5 cm²)" in field_info
    assert "Thinnest wall (estimate): 38.5 mm ± 3.2 mm" in field_info
    assert [row.text(column) for column in (1, 2, 3)] == [
        f"12.5{_EN_DASH}13.5",
        "38.5 ± 3.2",
        "12.5",
    ]
    _assert_decimals(_visible_texts(window), ".")


@pytest.mark.gui
def test_every_warning_number_uses_the_decimal_separator(window: "MainWindow") -> None:
    window.field_panel.set_result(_shown(_record(warnings=_WARNINGS)))
    polish = window.field_panel.warnings_text()
    for number in ("3,25", "12,5", "+12,5", "2,5"):
        assert number in polish
    assert not _DOT_DECIMAL.search(polish)

    window.set_language("en")
    english = window.field_panel.warnings_text()
    for number in ("3.25", "12.5", "+12.5", "2.5"):
        assert number in english
    assert not _COMMA_DECIMAL.search(english)


@pytest.mark.gui
def test_an_imported_and_analyzed_model_shows_polish_decimals(
    qapp: "QApplication", window: "MainWindow", tmp_path: Path
) -> None:
    assert window.load_model(_write_cube_stl(tmp_path / "part.stl", 0.0125), "m")
    _finish_job(qapp, window)
    assert "12,5 × 12,5 × 12,5 mm" in window.model_panel.info_text()  # noqa: RUF001
    _wait_for_analysis(qapp, window)
    _assert_decimals(_visible_texts(window), ",")

    window.set_language("en")
    assert "Size: 12.5 × 12.5 × 12.5 mm" in window.model_panel.info_text()  # noqa: RUF001
    _assert_decimals(_visible_texts(window), ".")


@pytest.mark.gui
def test_the_cli_output_keeps_the_dot_while_a_polish_window_is_open(
    window: "MainWindow",
) -> None:
    from mrfoundry.app.cli_analysis import _print_analysis
    from mrfoundry.app.field_panel import format_mm, format_spacing_mm
    from mrfoundry.app.modulus_text import modulus_texts
    from mrfoundry.app.wall_text import format_with_uncertainty_mm

    assert window.decimal_point() == ","
    out = io.StringIO()
    _print_analysis(_record(), out, "")
    printed = out.getvalue()
    assert "spacing: 12.5 x 12.5 x 13.5 mm" in printed
    assert "thinnest wall: 38.5 mm ± 3.2 mm" in printed
    assert "modulus: 12.5 mm (V = 12.35 cm3, A = 12.5 cm2)" in printed
    assert not _COMMA_DECIMAL.search(printed)
    # The shared helpers and the module functions of the panels keep the dot by default.
    assert format_with_uncertainty_mm(0.0384655, 0.0032) == ("38.5", "3.2")
    assert modulus_texts(_MODULUS).modulus_mm == "12.5"
    assert format_mm(0.0125) == "12.5"
    assert format_spacing_mm((0.0125, 0.0125, 0.0135)) == "12.5 × 12.5 × 13.5"  # noqa: RUF001
