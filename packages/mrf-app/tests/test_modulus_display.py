"""How the solidification modulus is shown: computed, undefined, or stored before it existed.

The ``mrf`` command and the desktop app format the figures with the same functions
(:mod:`mrfoundry.app.modulus_text`), so they show the same digits.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.distance_analysis import BODY_GAP_QUANTITY
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
    MODULUS_VOLUME_SAMPLED_QUANTITY,
)
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY
from mrfoundry.app.cli_analysis import volume_method_text
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.modulus_text import (
    COMPARISON_SHAPES,
    DEVIATION_LIMIT_PERCENT,
    FIRST_EXACT_VOLUME_VERSION,
    ModulusInterval,
    comparison_mm,
    deviation_percent,
    modulus_texts,
    volume_count_reason,
    volume_is_counted,
    volume_is_sampled,
)
from mrfoundry.core.units import format_significant
from mrfoundry.mesh import VolumeFallback, VoxelGrid
from mrfoundry.mesh.fill_check import SURFACE_ORIENTATION_QUANTITY, VOLUME_DEVIATION_QUANTITY
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY
from mrfoundry.mesh.resolution import VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY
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


COUNTED_WARNING = AnalysisWarning(
    code="low_confidence",
    message="counted",
    quantity=MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNDETERMINED_CELLS],
)


SAMPLED_WARNING = AnalysisWarning(
    code="out_of_range",
    message="sampled",
    quantity=MODULUS_VOLUME_SAMPLED_QUANTITY,
    value=0.00234,
    valid_max=0.001,
)


def test_an_exact_volume_has_an_interval_and_no_deviation() -> None:
    # An eighth of the cooling surface is missing: V/(A + U) = 1000 / (525 + 75) = 16.67 mm.
    lost = CUBE_MODULUS.model_copy(
        update={
            "cooling_area_m2": 0.0525,
            "unattributed_area_m2": 0.0075,
            "modulus_m": 1e-3 / 0.0525,
        }
    )
    texts = modulus_texts(lost, counted=False)
    assert texts.volume_deviation_percent is None
    assert texts.interval == ModulusInterval(low_mm="16.67", high_mm="19.05", missing_percent="12")
    # Counted, V is not exact, and the interval would be wrong.
    assert modulus_texts(lost).interval is None
    assert modulus_texts(lost).volume_deviation_percent == "+0.0"
    # No interval where its ends read the same, or without a modulus.
    assert modulus_texts(CUBE_MODULUS, counted=False).interval is None
    tiny = CUBE_MODULUS.model_copy(update={"unattributed_area_m2": 1e-9})
    assert modulus_texts(tiny, counted=False).interval is None
    undefined = lost.model_copy(update={"modulus_m": None, "cooling_area_m2": 0.0})
    assert modulus_texts(undefined, counted=False).interval is None
    # Surface with no metal on either side is not missing from A; surface lost to the grid is.
    for quantity, expected in (
        (MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY, None),
        (MODULUS_UNATTRIBUTED_SURFACE_QUANTITY, texts.interval),
    ):
        warning = AnalysisWarning(code="low_confidence", message="area", quantity=quantity)
        assert modulus_texts(lost, counted=False, warnings=[warning]).interval == expected
    # With both, the interval has the share of the lost surface alone, as its warning says.
    both = [
        AnalysisWarning(code="low_confidence", message="area", quantity=quantity, value=share)
        for quantity, share in (
            (MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY, 0.1),
            (MODULUS_UNATTRIBUTED_SURFACE_QUANTITY, 0.025),
        )
    ]
    expected = ModulusInterval(low_mm="18.57", high_mm="19.05", missing_percent="2.5")
    assert modulus_texts(lost, counted=False, warnings=both).interval == expected


def _walls_warning(value: float | None) -> AnalysisWarning:
    return AnalysisWarning(
        code="out_of_range",
        message="walls",
        quantity=MODULUS_UNRESOLVED_WALLS_QUANTITY,
        value=value,
    )


def test_a_modulus_with_lost_walls_is_not_for_a_riser() -> None:
    # Issue #2528: V/A counts the walls that the grid does not resolve, and a riser sized from it
    # can be too small.
    assert not modulus_texts(CUBE_MODULUS).not_for_riser
    assert modulus_texts(CUBE_MODULUS, warnings=[_walls_warning(None)]).not_for_riser


def test_the_report_says_beside_the_modulus_that_it_is_not_for_a_riser() -> None:
    from mrfoundry.report.html import (
        _RISER_MODULUS_QUANTITIES,
        _UNRESOLVED_WALLS_QUANTITY,
        _modulus_rows,
    )

    assert _UNRESOLVED_WALLS_QUANTITY == MODULUS_UNRESOLVED_WALLS_QUANTITY
    assert {
        MODULUS_UNRESOLVED_WALLS_QUANTITY,
        ZONE_BLOCK_MODULUS_QUANTITY,
        MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    } == _RISER_MODULUS_QUANTITIES
    rows = _modulus_rows(CUBE_MODULUS, [_walls_warning(None)])
    assert [name for name, _ in rows][:2] == ["Solidification modulus", "Modulus for a riser"]
    assert dict(rows)["Modulus for a riser"].startswith("not V/A")
    assert "Modulus for a riser" not in dict(_modulus_rows(CUBE_MODULUS, []))


def test_the_volume_method_follows_from_the_record_and_its_warnings() -> None:
    assert not volume_is_counted(CUBE_MODULUS, [])
    assert volume_is_counted(CUBE_MODULUS, [COUNTED_WARNING])
    assert volume_count_reason([COUNTED_WARNING]) is VolumeFallback.UNDETERMINED_CELLS
    # Every version before 8 counted, without a warning about it.
    older = CUBE_MODULUS.model_copy(update={"version": "7"})
    assert volume_is_counted(older, [])
    assert volume_count_reason([]) is None
    # Overlapping bodies: estimated in part, but not counted.
    assert volume_is_sampled([SAMPLED_WARNING])
    assert not volume_is_counted(CUBE_MODULUS, [SAMPLED_WARNING])
    assert not volume_is_sampled([COUNTED_WARNING])


def test_the_command_line_names_every_reason_of_a_counted_volume() -> None:
    assert volume_method_text(False, None).startswith("exact")
    assert "estimated where bodies overlap" in volume_method_text(False, None, sampled=True)
    assert volume_method_text(True, None) == "counted in whole voxels"
    texts = {volume_method_text(True, reason) for reason in VolumeFallback}
    assert len(texts) == len(VolumeFallback)
    assert all(text.startswith("counted in whole voxels (") for text in texts)


def test_the_report_mirrors_the_volume_quantities_and_version() -> None:
    from mrfoundry.report import html

    prefix = html._VOLUME_COUNTED_QUANTITY_PREFIX
    assert set(MODULUS_VOLUME_COUNTED_QUANTITIES) == set(VolumeFallback)
    assert all(q.startswith(prefix) for q in MODULUS_VOLUME_COUNTED_QUANTITIES.values())
    assert html._FIRST_EXACT_VOLUME_VERSION == FIRST_EXACT_VOLUME_VERSION
    exact = html._modulus_volume_method(CUBE_MODULUS, [])
    counted = html._modulus_volume_method(CUBE_MODULUS, [COUNTED_WARNING])
    older = html._modulus_volume_method(CUBE_MODULUS.model_copy(update={"version": "7"}), [])
    assert exact.startswith("exact")
    assert counted == "counted in whole voxels (the warnings give the reason)"
    assert older == "counted in whole voxels"
    assert html._VOLUME_SAMPLED_QUANTITY == MODULUS_VOLUME_SAMPLED_QUANTITY
    sampled = html._modulus_volume_method(CUBE_MODULUS, [SAMPLED_WARNING])
    assert sampled == volume_method_text(False, None, sampled=True)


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
    volume = "Volume V: exact, from the part of every voxel that is metal"
    assert f"A = 600 cm²)\n{volume}\nFor comparison only" in info
    assert "carries this error" not in info
    assert "plate 50 mm, cylinder 25 mm, sphere 16.67 mm" in info
    assert info.index("Solidification modulus") < info.index("For comparison only")

    # Surface missing from A: the interval.
    lost = CUBE_MODULUS.model_copy(update={"unattributed_area_m2": 0.02})
    panel.set_result(_shown(_record(modulus=lost)))
    assert (
        f"{volume}\nThe modulus lies between 12.5 mm and 16.67 mm: 25 % of the casting surface "
        "has no voxel near it and is missing from A\n"
    ) in panel.info_text()

    # Bodies that overlap: estimated in part.
    panel.set_result(_shown(_record(warnings=[SAMPLED_WARNING])))
    sampled = "from the part of every voxel that is metal, estimated where bodies overlap (see"
    assert f"Volume V: {sampled}" in panel.info_text()
    assert "exact, from the part" not in panel.info_text()
    assert panel.warning_message(SAMPLED_WARNING).startswith(
        "The solidification modulus is typically right within 0.2 %, not exact: bodies"
    )

    # Counted in whole voxels: the deviation the modulus carries (review on #56).
    coarse = CUBE_MODULUS.model_copy(update={"volume_m3": 1.2051e-3})
    panel.set_result(_shown(_record(modulus=coarse, warnings=[COUNTED_WARNING])))
    assert (
        "Volume V: counted in whole voxels\nVoxel volume vs model volume: +20.5 % (the modulus "
        "carries this error; tolerance 8 %)\n"
    ) in panel.info_text()
    unchecked = CUBE_MODULUS.model_copy(update={"reference_volume_m3": None})
    panel.set_result(_shown(_record(modulus=unchecked, warnings=[COUNTED_WARNING])))
    assert "Volume V: counted in whole voxels" in panel.info_text()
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
def test_the_field_panel_names_no_volume_method_without_a_voxel(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    empty = CUBE_MODULUS.model_copy(
        update={"modulus_m": None, "volume_m3": 0.0, "cooling_area_m2": 0.0}
    )
    panel = FieldPanel()
    panel.set_result(_shown(_record(modulus=empty)))
    info = panel.info_text()
    assert "undefined (V = 0 cm³, A = 0 cm²)\nFor comparison only" in info
    assert "Volume V:" not in info
    # The same for a volume counted in whole voxels, as in every version before 8.
    panel.set_result(_shown(_record(modulus=empty.model_copy(update={"version": "7"}))))
    assert "Volume V:" not in panel.info_text()
    assert "Voxel volume vs model volume" not in panel.info_text()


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
        AnalysisWarning(
            code="out_of_range",
            message="x",
            quantity=MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
            value=0.1,
        ),
        COUNTED_WARNING,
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
        "The solidification modulus may be too large: up to {share} % of its cooling "
        "surface has no voxel of the casting nearby and is not counted, so the modulus "
        "can be up to {share} % lower. Give a finer voxel spacing."
    )
    assert too_large.format(share="20.0") in text
    unoriented = _translated(
        "The solidification modulus is unreliable: up to {share} % of its cooling surface has "
        "no voxel of the casting nearby and is not counted. The triangles of the model are not "
        "consistently oriented, so the voxel grid is empty where bodies overlap, whatever its "
        "spacing, and the modulus can be too large or too small. Repair the orientation in CAD."
    )
    assert unoriented.format(share="10.0") in text
    join = _translated(
        "Overlapping bodies or voids of the model have surfaces in the same voxel, and how "
        "much metal it holds is not known. Join them into one in the CAD program."
    )
    assert join in text
    info = panel.info_text()
    modulus = _translated("Solidification modulus: {modulus} mm (V = {volume} cm³, A = {area} cm²)")
    assert modulus.format(modulus="16.67", volume="1000", area="600") in info
    deviation = _translated(
        "Voxel volume vs model volume: {deviation} % (the modulus carries this error; "
        "tolerance {limit} %)"
    )
    assert deviation.format(deviation="+0.0", limit="8") in info


@pytest.mark.gui
def test_the_orientation_warning_says_when_thin_sections_were_not_checked(
    qapp: "QApplication", polish: None
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    start = (
        "The voxel volume was not checked against the model: the triangles of the surface mesh "
        "are not consistently oriented, so the volume of the model is not known. Where bodies "
        "overlap, the voxel grid is empty, whatever its spacing. "
    )
    thin = (
        "Thin sections were not checked either, so thin parts can be missing from the grid and "
        "an estimated thinnest wall can be too large. "
    )
    unchecked = _translated(f"{start}{thin}Repair the orientation in CAD.")
    plain = _translated(f"{start}Repair the orientation in CAD.")
    warning = AnalysisWarning(
        code="out_of_range", message="x", quantity=SURFACE_ORIENTATION_QUANTITY
    )
    panel = FieldPanel()
    for source, shown, absent in (("estimated", unchecked, plain), ("given", plain, unchecked)):
        record = _record(warnings=[warning], thinnest_wall_source=source)
        panel.set_result(_shown(record))
        assert shown in panel.warnings_text()
        assert absent not in panel.warnings_text()


@pytest.mark.gui
def test_the_shown_analysis_tells_whether_the_cell_limit_set_the_grid(
    qapp: "QApplication",
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    no_finer = "The cell limit does not allow a finer voxel spacing."
    deviation = AnalysisWarning(
        code="out_of_range", message="x", quantity=VOLUME_DEVIATION_QUANTITY, value=0.1
    )
    limit = AnalysisWarning(
        code="low_confidence", message="x", quantity=CELL_LIMIT_QUANTITY, value=0.01
    )
    panel = FieldPanel()
    for warnings in ([deviation, limit], [deviation]):
        panel.set_result(_shown(_record(warnings=warnings)))
        assert (no_finer in panel.warnings_text()) == (limit in warnings)
        assert ("ive a finer voxel spacing" in panel.warnings_text()) == (limit not in warnings)
    # The English message of a warning without its value can be one sentence.
    panel.set_result(_shown(_record(warnings=[limit])))
    assert panel.warning_message(deviation.model_copy(update={"value": None})) == f"x {no_finer}"


@pytest.mark.gui
def test_a_stored_warning_about_a_gap_or_a_notch_advises_no_finer_spacing_at_the_cell_limit(
    qapp: "QApplication", polish: None
) -> None:
    from mrfoundry.app.field_panel import _OLD_BODY_GAP_START, FieldPanel

    advice = _translated("A finer voxel spacing may help with a gap, but not with a notch.")
    no_finer = _translated("The cell limit does not allow a finer voxel spacing.")
    old = AnalysisWarning(
        code="low_confidence",
        message=f"{_OLD_BODY_GAP_START} apart",
        quantity=BODY_GAP_QUANTITY,
        value=0.001,
        valid_min=0.002,
    )
    limit = AnalysisWarning(
        code="low_confidence", message="x", quantity=CELL_LIMIT_QUANTITY, value=0.01
    )
    panel = FieldPanel()
    for warnings in ([old, limit], [old]):
        panel.set_result(_shown(_record(warnings=warnings)))
        text = panel.warning_message(old)
        assert (no_finer in text) == (limit in warnings)
        assert (advice in text) == (limit not in warnings)
        assert "{" not in text


@pytest.mark.gui
def test_only_a_given_wall_is_named_at_the_cell_limit(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    few = AnalysisWarning(
        code="low_confidence", message="x", quantity=VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY, value=1
    )
    limit = AnalysisWarning(
        code="low_confidence", message="x", quantity=CELL_LIMIT_QUANTITY, value=0.01
    )
    panel = FieldPanel()
    for source in ("given", "estimated"):
        panel.set_result(_shown(_record(warnings=[few, limit], thinnest_wall_source=source)))
        text = panel.warning_message(few)
        assert ("A given thinnest wall must not be thicker" in text) == (source == "given")
        assert text.endswith("The cell limit does not allow a finer voxel spacing.")


@pytest.mark.gui
def test_the_panel_gives_both_moduli_of_a_casting_with_closed_gaps(
    qapp: "QApplication", polish: None
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    warning = AnalysisWarning(
        code="low_confidence",
        message="x",
        quantity=MODULUS_CLOSED_GAPS_QUANTITY,
        value=0.0125,
        valid_min=0.0,
        valid_max=0.01,
    )
    panel.set_result(_shown(_record(warnings=[warning])))
    text = _translated(
        "{share} % of the cooling area lies in gaps narrower than a voxel between bodies that "
        "the voxel grid joins. If the gaps are real, the solidification modulus of {modulus} mm "
        "holds. If the bodies touch there, it is too small: without that area it is {joined} mm, "
        "where wider parts of the gaps still count. Join the bodies into one in the CAD program, "
        "or draw one of them so that it reaches into the other, without a hole for it. A finer "
        "voxel spacing does not correct this."
    )
    expected = text.format(share="20.0", modulus=panel.mm(0.01), joined=panel.mm(0.0125))
    assert expected in panel.warnings_text()


@pytest.mark.gui
def test_the_panel_gives_both_moduli_of_a_casting_with_gaps_that_count_as_contact(
    qapp: "QApplication", polish: None
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    warning = AnalysisWarning(
        code="low_confidence",
        message="x",
        quantity=MODULUS_CONTACT_GAPS_QUANTITY,
        value=0.01,
        valid_min=0.0125,
    )
    panel.set_result(_shown(_record(warnings=[warning])))
    text = _translated(
        "{share} % of the surface lies in gaps between bodies that are no wider "
        "than the error of the facets of this model. They count as contact, so this surface is "
        "not in the cooling area. If the gaps are real, the solidification modulus of {modulus} "
        "mm is too large: with that surface it is {with_gaps} mm. Join bodies that touch into "
        "one in the CAD program."
    )
    expected = text.format(share="20.0", modulus=panel.mm(0.0125), with_gaps=panel.mm(0.01))
    assert expected in panel.warnings_text()
    # A region whose whole surface lies in such gaps has no modulus, so the warning has no range.
    panel.set_result(_shown(_record(warnings=[warning.model_copy(update={"valid_min": None})])))
    text = _translated(
        "All of the surface here lies in gaps between bodies that are no wider than the error of "
        "the facets of this model. They count as contact, so there is no cooling area and no "
        "modulus. If the gaps are real, the solidification modulus is {with_gaps} mm. Join bodies "
        "that touch into one in the CAD program."
    )
    assert text.format(with_gaps=panel.mm(0.01)) in panel.warnings_text()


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
        warnings = [COUNTED_WARNING, _deviation_warning(fraction)]
        record = _record(modulus=_deviated(fraction), warnings=warnings)
        panel.set_result(_shown(record))
        assert _DEVIATION_WARNING.format(deviation=shown, limit="8") in panel.warnings_text()
        assert _DEVIATION_LINE.format(deviation=shown, limit="8") in panel.info_text()
    panel.set_result(_shown(_record(modulus=_deviated(0.07996), warnings=[COUNTED_WARNING])))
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
        warnings = [COUNTED_WARNING, _deviation_warning(fraction)]
        record = _record(modulus=_deviated(fraction), warnings=warnings)
        panel.set_result(_shown(record))
        assert warning.format(deviation=shown, limit="8") in panel.warnings_text()
        assert line.format(deviation=shown, limit="8") in panel.info_text()
    panel.set_result(_shown(_record(modulus=_deviated(0.07996), warnings=[COUNTED_WARNING])))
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
