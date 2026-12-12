"""How the solidification modulus is shown: computed, undefined, or stored before it existed.

The ``mrf`` command and the desktop app format the figures with the same functions
(:mod:`mrfoundry.app.modulus_text`), so they show the same digits.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.modulus_text import (
    COMPARISON_SHAPES,
    DEVIATION_LIMIT_PERCENT,
    comparison_mm,
    deviation_percent,
    modulus_texts,
)
from mrfoundry.core.units import format_significant
from mrfoundry.mesh import VoxelGrid
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, AnalysisWarning, ModulusRecord

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

# A 100 mm cube: V = 1000 cm3, A = 600 cm2, M = a/6 = 16.67 mm.
CUBE_MODULUS = ModulusRecord(
    method=MODULUS_METHOD,
    version=MODULUS_METHOD_VERSION,
    modulus_m=0.1 / 6,
    volume_m3=1e-3,
    cooling_area_m2=0.06,
    reference_volume_m3=1e-3,
)


def test_modulus_texts_use_mm_cm3_and_cm2() -> None:
    texts = modulus_texts(CUBE_MODULUS)
    assert (texts.modulus_mm, texts.volume_cm3, texts.area_cm2) == ("16.67", "1000", "600")
    undefined = modulus_texts(CUBE_MODULUS.model_copy(update={"modulus_m": None}))
    assert undefined.modulus_mm is None


def test_modulus_texts_never_use_an_exponent() -> None:
    large = modulus_texts(
        CUBE_MODULUS.model_copy(update={"volume_m3": 12e-3, "cooling_area_m2": 0.12})
    )
    assert (large.volume_cm3, large.area_cm2) == ("12000", "1200")
    small = modulus_texts(CUBE_MODULUS.model_copy(update={"volume_m3": 4e-11}))
    assert small.volume_cm3 == "0.00004"


def test_modulus_texts_give_the_voxel_volume_deviation_in_percent() -> None:
    # Review on #56: the voxel volume deviation the modulus carries is shown next to it.
    assert modulus_texts(CUBE_MODULUS).volume_deviation_percent == "+0.0"
    # The sphere of the review, 6 voxels across: V_voxels is 20.51 % above V_model.
    coarse = CUBE_MODULUS.model_copy(update={"volume_m3": 1.2051e-3})
    assert modulus_texts(coarse).volume_deviation_percent == "+20.5"
    smaller = CUBE_MODULUS.model_copy(update={"volume_m3": 0.9e-3})
    assert modulus_texts(smaller).volume_deviation_percent == "-10.0"
    # A rounded tiny negative deviation is not shown as "-0.0".
    tiny = CUBE_MODULUS.model_copy(update={"volume_m3": 1e-3 * (1.0 - 1e-9)})
    assert modulus_texts(tiny).volume_deviation_percent == "+0.0"
    # No reference volume: no deviation.
    unchecked = CUBE_MODULUS.model_copy(update={"reference_volume_m3": None})
    assert modulus_texts(unchecked).volume_deviation_percent is None
    assert DEVIATION_LIMIT_PERCENT == f"{100.0 * MODULUS_VOLUME_DEVIATION_RTOL:g}" == "8"


def _deviated(fraction: float) -> ModulusRecord:
    """The cube modulus with a voxel volume ``fraction`` away from the model volume."""
    return CUBE_MODULUS.model_copy(update={"volume_m3": 1e-3 * (1.0 + fraction)})


def test_a_deviation_beyond_the_tolerance_is_never_shown_as_the_tolerance() -> None:
    # Issue #963: 0.0804 against 8 % read "+8.0", as if it were allowed; decimals are added
    # until the shown number is beyond the tolerance, on either side.
    assert MODULUS_VOLUME_DEVIATION_RTOL == 0.08
    assert modulus_texts(_deviated(0.0804)).volume_deviation_percent == "+8.04"
    assert modulus_texts(_deviated(-0.0801)).volume_deviation_percent == "-8.01"
    assert deviation_percent(0.0804) == "+8.04"
    assert deviation_percent(-0.0801) == "-8.01"
    assert deviation_percent(0.0800004) == "+8.00004"
    # The smallest double beyond the tolerance still reads beyond it.
    assert float(deviation_percent(0.08000000000000002)) > 8.0
    # A deviation that rounds clearly beyond the tolerance keeps one decimal.
    assert deviation_percent(0.0806) == "+8.1"
    assert deviation_percent(-0.35) == "-35.0"


def test_a_deviation_inside_the_tolerance_is_never_shown_as_the_tolerance() -> None:
    # Issue #963: 0.07996 is allowed, but "+8.0" would sit on the tolerance; decimals are
    # added until the shown number is inside it.
    assert modulus_texts(_deviated(0.07996)).volume_deviation_percent == "+7.996"
    assert modulus_texts(_deviated(-0.07996)).volume_deviation_percent == "-7.996"
    assert deviation_percent(0.0799) == "+7.99"
    # Exactly at the tolerance the deviation is allowed (the warning fires only beyond it),
    # and the shown number equals it.
    assert deviation_percent(0.08) == "+8.0"
    assert deviation_percent(-0.08) == "-8.0"
    # Far from the tolerance, and without one, one decimal.
    assert deviation_percent(0.0704) == "+7.0"
    assert deviation_percent(0.0804, None) == "+8.0"
    # Another tolerance: the shown number is compared with the tolerance as it is printed
    # ("7" for 0.07), not with 100 times it (7.000000000000001), which "+7.0" lies below.
    assert format_significant(100.0 * 0.07) == "7"
    assert 100.0 * 0.07 > 7.0
    assert deviation_percent(0.06999999, 0.07) == "+6.999999"


def test_the_comparison_divides_r_by_the_shape_factor() -> None:
    assert COMPARISON_SHAPES == ("plate", "cylinder", "sphere")
    assert comparison_mm(0.05) == [
        ("plate", 1, "50"),
        ("cylinder", 2, "25"),
        ("sphere", 3, "16.67"),
    ]


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "4",
        "created_at": datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
        "input_model": AnalysisInputRef(
            path="input/cube.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        "grid": {"shape": [3, 3, 3]},
        "spacing_m": (0.01, 0.01, 0.01),
        "max_distance_m": 0.05,
        "thinnest_wall_m": 0.1,
        "thinnest_wall_source": "given",
        "voxels_across_thinnest_wall": 10.0,
        "min_voxels_across_wall": 4.0,
        "modulus": CUBE_MODULUS,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _shown(record: AnalysisRecord) -> ShownAnalysis:
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    return ShownAnalysis.from_record(record, distance_field_m(grid))


@pytest.fixture
def polish(qapp: "QApplication") -> Iterator[None]:
    """Install the Polish translation for the duration of a test."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


@pytest.mark.gui
def test_the_field_panel_shows_the_modulus_and_the_comparison(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(_shown(_record()))
    info = panel.info_text()
    assert "Solidification modulus: 16.67 mm (V = 1000 cm³, A = 600 cm²)\n" in info
    deviation = (
        "Voxel volume vs model volume: +0.0 % (the modulus carries this error; tolerance 8 %)"
    )
    assert f"A = 600 cm²)\n{deviation}\n" in info
    assert "plate 50 mm, cylinder 25 mm, sphere 16.67 mm" in info
    assert info.index("Solidification modulus") < info.index("For comparison only")

    coarse = CUBE_MODULUS.model_copy(update={"volume_m3": 1.2051e-3})
    panel.set_result(_shown(_record(modulus=coarse)))
    assert "Voxel volume vs model volume: +20.5 %" in panel.info_text()
    unchecked = CUBE_MODULUS.model_copy(update={"reference_volume_m3": None})
    panel.set_result(_shown(_record(modulus=unchecked)))
    assert "Voxel volume vs model volume" not in panel.info_text()

    panel.set_result(_shown(_record(modulus=None)))
    assert "Solidification modulus: not computed (stored before it was added)" in (
        panel.info_text()
    )
    assert "Voxel volume vs model volume" not in panel.info_text()
    undefined = CUBE_MODULUS.model_copy(update={"modulus_m": None})
    panel.set_result(_shown(_record(modulus=undefined)))
    assert "Solidification modulus: undefined (V = 1000 cm³, A = 600 cm²)" in panel.info_text()


@pytest.mark.gui
def test_the_modulus_warnings_are_translated(qapp: "QApplication", polish: None) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    warnings = [
        AnalysisWarning(
            code="out_of_range",
            message="x",
            quantity=MODULUS_VOLUME_DEVIATION_QUANTITY,
            value=0.35,
            valid_min=-MODULUS_VOLUME_DEVIATION_RTOL,
            valid_max=MODULUS_VOLUME_DEVIATION_RTOL,
        ),
        AnalysisWarning(
            code="out_of_range",
            message="x",
            quantity=MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
            value=0.2,
        ),
    ]
    panel.set_result(_shown(_record(warnings=warnings)))
    text = panel.warnings_text()
    # The Polish translations are looked up in the installed catalog, so the test source
    # holds no Polish text (rule 0); each must differ from its English source.
    unreliable = _translated(
        "The solidification modulus is unreliable: the voxel volume differs from the "
        "volume of the model by {deviation} % (at most {limit} % allowed), and the "
        "modulus carries this error. Give a finer voxel spacing."
    )
    assert unreliable.format(deviation="+35.0", limit="8") in text
    too_large = _translated(
        "The solidification modulus may be too large: {share} % of the casting surface "
        "has no voxel of the casting nearby, so its cooling area is not counted. Give "
        "a finer voxel spacing."
    )
    assert too_large.format(share="20.0") in text
    info = panel.info_text()
    modulus = _translated("Solidification modulus: {modulus} mm (V = {volume} cm³, A = {area} cm²)")
    assert modulus.format(modulus="16.67", volume="1000", area="600") in info
    deviation = _translated(
        "Voxel volume vs model volume: {deviation} % (the modulus carries this error; "
        "tolerance {limit} %)"
    )
    assert deviation.format(deviation="+0.0", limit="8") in info


_DEVIATION_WARNING = (
    "The solidification modulus is unreliable: the voxel volume differs from the "
    "volume of the model by {deviation} % (at most {limit} % allowed), and the "
    "modulus carries this error. Give a finer voxel spacing."
)
_DEVIATION_LINE = (
    "Voxel volume vs model volume: {deviation} % (the modulus carries this error; "
    "tolerance {limit} %)"
)


def _deviation_warning(fraction: float) -> AnalysisWarning:
    return AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity=MODULUS_VOLUME_DEVIATION_QUANTITY,
        value=fraction,
        valid_min=-MODULUS_VOLUME_DEVIATION_RTOL,
        valid_max=MODULUS_VOLUME_DEVIATION_RTOL,
    )


@pytest.mark.gui
def test_the_field_panel_never_shows_a_deviation_beyond_the_tolerance_as_it(
    qapp: "QApplication",
) -> None:
    # Issue #963: the warning and the info line read "+8.0 % (at most 8 % allowed)".
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    for fraction, shown in ((0.0804, "+8.04"), (-0.0801, "-8.01")):
        record = _record(modulus=_deviated(fraction), warnings=[_deviation_warning(fraction)])
        panel.set_result(_shown(record))
        assert _DEVIATION_WARNING.format(deviation=shown, limit="8") in panel.warnings_text()
        assert _DEVIATION_LINE.format(deviation=shown, limit="8") in panel.info_text()
    panel.set_result(_shown(_record(modulus=_deviated(0.07996))))
    assert _DEVIATION_LINE.format(deviation="+7.996", limit="8") in panel.info_text()


@pytest.mark.gui
def test_the_polish_field_panel_never_shows_a_deviation_beyond_the_tolerance_as_it(
    qapp: "QApplication", polish: None
) -> None:
    # Issue #963, with the decimal comma of the Polish UI (the main window gives the panel
    # its decimal separator; here the panel stands alone).
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.decimal_point = lambda: ","
    warning = _translated(_DEVIATION_WARNING)
    line = _translated(_DEVIATION_LINE)
    for fraction, shown in ((0.0804, "+8,04"), (-0.0801, "-8,01")):
        record = _record(modulus=_deviated(fraction), warnings=[_deviation_warning(fraction)])
        panel.set_result(_shown(record))
        assert warning.format(deviation=shown, limit="8") in panel.warnings_text()
        assert line.format(deviation=shown, limit="8") in panel.info_text()
    panel.set_result(_shown(_record(modulus=_deviated(0.07996))))
    assert line.format(deviation="+7,996", limit="8") in panel.info_text()


def _translated(source: str) -> str:
    """The translation of a field-panel text in the installed catalog, never the source."""
    from PySide6.QtCore import QCoreApplication

    text = QCoreApplication.translate("FieldPanel", source)
    assert text != source, f"no translation installed for {source!r}"
    return text


@pytest.mark.gui
def test_the_project_table_shows_the_modulus(qapp: "QApplication") -> None:
    from mrfoundry.app.project_panel import ProjectPanel
    from mrfoundry.project import CastingModelRef, Project

    when = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
    project = Project(
        name="Cube",
        casting_model=CastingModelRef(path="input/cube.stl", original_units="mm", scale_to_m=1e-3),
        created_at=when,
        modified_at=when,
        analyses=[_record(), _record(modulus=None)],
    )
    panel = ProjectPanel()
    panel.set_project(project, None)
    assert panel.row_texts(0)[3] == "16.67"
    # Stored before the modulus was computed: an en dash, explained in the tool tip.
    assert panel.row_texts(1)[3] == "\u2013"
    first = panel.analyses_list.topLevelItem(0)
    second = panel.analyses_list.topLevelItem(1)
    assert first is not None
    assert second is not None
    assert first.toolTip(3).endswith("V = 1000 cm³, A = 600 cm²")
    assert second.toolTip(3).startswith("Not computed")
