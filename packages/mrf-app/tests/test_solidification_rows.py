"""The rows of a solidification run, and its window texts in English and Polish.

The runs are made here with FICTITIOUS materials; every expected number is written out or taken
from the run, never from the module under test.
"""

from __future__ import annotations

import dataclasses
import importlib
import sys
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PySide6.QtWidgets import QApplication

from mrfoundry.app import solidification_texts as texts
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.cli_solidify import _time, estimate_lines, solidification_lines
from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.solidification_rows import (
    TimeCell,
    duration_cell,
    estimate_rows,
    pocket_rows,
    progress_row,
    solidification_rows,
    time_cell,
)
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.mesh import MaterialCategory
from mrfoundry.project import AnalysisWarning
from mrfoundry.solid import IsolationCause, RunSettings
from mrfoundry.workflow import (
    STAGE_GRID_GENERATION,
    STAGE_SOLIDIFICATION,
    BodyRole,
    CutOffPocket,
    CutOffPockets,
    MoldAssemblyBody,
    RunEstimate,
    RunProgress,
    SolidificationInputs,
    SolidificationRun,
    SourcedValue,
    run_solidification,
)
from mrfoundry.workflow.solidification import SEPARATE_CASTINGS_QUANTITY

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")
helpers = importlib.import_module("solidification_dialog_helpers")


def _run(folder: Path, end_time_s: float, *, stop: bool = False) -> SolidificationRun:
    """A cube of 40 mm with a riser of 20 mm on it, in voxels of 5 mm."""
    registry = build_reader_registry()
    meshes = []
    for name, bounds in {
        "cube": ((0, 0, 0), (40, 40, 40)),
        "riser": ((10, 10, 40), (30, 30, 60)),
    }.items():
        trimesh.creation.box(bounds=bounds).export(folder / f"{name}.stl")
        meshes.append(registry.read(folder / f"{name}.stl", "mm").mesh)
    layer = public_layer()
    assert layer is not None
    profile = load_profile(
        fake.write_profile(folder / "profile"), public_materials_dir=layer.materials_dir
    )
    return run_solidification(
        meshes[0],
        SolidificationInputs(
            settings=RunSettings(end_time_s=end_time_s, stop_when_solid=True),
            alloy_id=fake.ALLOY,
            sand_material=fake.SAND,
            pour_temperature_k=SourcedValue(1000.0, ()),
            mold_temperature_k=SourcedValue(300.0, ()),
            sand_thickness_m=0.02,
            spacing_m=0.005,
            bodies=(MoldAssemblyBody("top", BodyRole.RISER, meshes[1]),),
        ),
        resolver=ProfileResolver(profile),
        stop_requested=(lambda: True) if stop else None,
    )


@pytest.fixture(scope="module")
def solid(tmp_path_factory: pytest.TempPathFactory) -> SolidificationRun:
    return _run(tmp_path_factory.mktemp("solid"), 1000.0)


@pytest.fixture(scope="module")
def unfinished(tmp_path_factory: pytest.TempPathFactory) -> SolidificationRun:
    return _run(tmp_path_factory.mktemp("unfinished"), 4.5)


@pytest.fixture(scope="module")
def stopped(tmp_path_factory: pytest.TempPathFactory) -> SolidificationRun:
    return _run(tmp_path_factory.mktemp("stopped"), 1000.0, stop=True)


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


def test_the_rows_of_the_pockets(solid: SolidificationRun) -> None:
    cut = CutOffPocket(
        IsolationCause.CUT_OFF, 90.0, (0.0125, 0.0175, 0.0225), 40, 5.0e-6, 0.0004, 120.0
    )
    never = CutOffPocket(IsolationCause.NO_RISER, 0.0, (0.0, 0.0, 0.0), 30, 3.75e-6, 1.0, None)
    first, second = pocket_rows(
        CutOffPockets(True, (cut, never), 0, 200.0), solid.result.domain, ","
    )
    assert first.cause is IsolationCause.CUT_OFF
    assert first.time == TimeCell(90.0, "90", "1,5")
    assert first.position_mm == ("12,5", "17,5", "22,5")
    assert (first.volume_cm3, first.casting_percent) == ("5", "<0,1")
    assert first.connected_again == TimeCell(120.0, "120", "2")
    assert (second.time, second.connected_again) == (None, None)
    assert (second.volume_cm3, second.casting_percent) == ("3,75", "100")


def test_the_rows_of_a_finished_run(solid: SolidificationRun) -> None:
    rows = solidification_rows(solid)
    times = solid.result.solidification_time_s
    ids = solid.result.domain.material_ids
    assert [(body.name, body.category) for body in rows.bodies] == [
        ("casting", MaterialCategory.CASTING),
        ("top", MaterialCategory.RISER),
    ]
    assert [body.volume_cm3 for body in rows.bodies] == ["64", "8"]
    for body in rows.bodies:
        (number,) = [
            index
            for index in np.unique(ids)
            if solid.result.domain.table[int(index)].category is body.category
        ]
        latest = float(np.nanmax(times[ids == number]))
        assert body.solid_after == TimeCell(latest, f"{latest:.4g}", None)
        assert body.unfinished_percent == "0"
    assert rows.solid_after == rows.bodies[0].solid_after
    assert rows.unfinished_percent == "0"
    assert not rows.stopped
    assert rows.spacing_mm == ("5", "5", "5")
    assert rows.warning_count == len({warning.message for warning in solid.warnings})


def test_the_last_place_is_a_voxel_with_the_latest_time(solid: SolidificationRun) -> None:
    place = solidification_rows(solid).last_place
    assert place is not None
    assert place.category is MaterialCategory.CASTING
    domain, times = solid.result.domain, solid.result.solidification_time_s
    cell = tuple(
        round((float(text) / 1000.0 - origin) / spacing - 0.5)
        for text, origin, spacing in zip(
            place.position_mm, domain.origin_m, domain.spacing_m, strict=True
        )
    )
    assert times[cell] == np.nanmax(times)


def test_a_run_that_is_not_solid_has_no_time_and_no_last_place(
    unfinished: SolidificationRun,
) -> None:
    rows = solidification_rows(unfinished, ",")
    casting, riser = rows.bodies
    assert rows.solid_after is None
    assert rows.last_place is None
    assert casting.solid_after is None
    assert riser.solid_after is not None  # solid before the casting
    assert riser.unfinished_percent == "0"
    share = unfinished.regions[0].unfinished_volume_m3 / unfinished.regions[0].volume_m3
    assert casting.unfinished_percent == f"{100 * share:.1f}".replace(".", ",")
    assert rows.end == TimeCell(4.5, "4,5", None)


@pytest.mark.parametrize(
    ("share", "text"),
    [(0.0, "0"), (1e-9, "<0,1"), (0.5, "50,0"), (1 - 1e-9, ">99,9"), (1.0, "100")],
)
def test_a_share_reads_0_or_100_only_when_it_is_that(share: float, text: str) -> None:
    assert progress_row(RunProgress(1.0, 2.0, 1, 2, share, 0.0), ",").solid_percent == text


def test_a_time_has_minutes_from_one_minute_on() -> None:
    assert time_cell(59.99) == TimeCell(59.99, "59.99", None)
    assert time_cell(60.0) == TimeCell(60.0, "60", "1")
    assert time_cell(90.0, ",") == TimeCell(90.0, "90", "1,5")


@pytest.mark.parametrize(
    ("duration_s", "text"),
    [
        (12.5, "12.5 s"),
        (90.0, "90 s (1.5 min)"),
        (7199.0, "7199 s (120 min)"),
        (7200.0, "7200 s (2 h)"),
        (172_700.0, "172700 s (47.98 h)"),
        (172_799.0, "172800 s (48 h)"),
        (172_800.0, "172800 s (2 days)"),
        (65_180_000.0, "65180000 s (754.4 days)"),  # the example of issue #3250
        # Rounded up: to the nearest, these would be 7200 s, 2.778 h and 11.57 days.
        (7200.4, "7201 s (2.001 h)"),
        (10_001.0, "10010 s (2.779 h)"),
        (1_000_000.0, "1000000 s (11.58 days)"),
        # Exactly 2.02 h, although the quotient of the floats is a little more.
        (7272.0, "7272 s (2.02 h)"),
    ],
)
def test_a_long_duration_is_in_hours_or_days_in_the_command_and_the_window(
    duration_s: float, text: str, switcher: LanguageSwitcher
) -> None:
    switcher.set_language("en")
    estimate = estimate_rows(
        RunEstimate(
            cells=10,
            metal_cells=2,
            memory_bytes=2_500_000,
            time_step_s=0.5,
            time_steps=4,
            duration_s=duration_s,
        )
    )
    assert estimate_lines(estimate, may_end_earlier=True)[-1] == (
        f"estimate duration: at most about {text} on this computer"
    )
    assert texts.estimate_texts(estimate, may_end_earlier=True)[-1] == (
        f"Duration on this computer: at most about {text}"
    )
    left = progress_row(RunProgress(1.0, 2.0, 1, 2, 0.5, duration_s))
    assert _time(left.remaining) == text
    assert texts.progress_text(left).endswith(f"Time left: at most about {text}.")


@pytest.mark.parametrize("unit_s", [3600.0, 86_400.0])
def test_a_long_duration_never_reads_less_than_it_is(unit_s: float) -> None:
    for step in range(500):
        duration_s = unit_s * (2.0 + step * 0.0437)
        cell = duration_cell(duration_s)
        shown = cell.hours if unit_s == 3600.0 else cell.days
        assert shown is not None
        assert Decimal(shown) * Decimal(unit_s) >= Decimal(duration_s)
        assert Decimal(cell.seconds) >= Decimal(duration_s)


def test_the_end_of_a_long_run_stays_in_minutes(unfinished: SolidificationRun) -> None:
    result = replace(unfinished.result, end_time_s=180_000.0)
    rows = solidification_rows(replace(unfinished, result=result))
    assert rows.end == TimeCell(180_000.0, "180000", "3000")


def test_simulated_times_stay_in_minutes(switcher: LanguageSwitcher) -> None:
    assert time_cell(180_000.0) == TimeCell(180_000.0, "180000", "3000")
    row = progress_row(RunProgress(180_000.0, 200_000.0, 1, 2, 0.5, 180_000.0), ",")
    assert _time(row.time) == "180000 s (3000 min)"
    switcher.set_language("pl")
    assert texts.time_text(row.time) == "180000 s (3000 min)"
    assert texts.time_text(row.remaining) == "180000 s (2,084 d)"
    assert texts.time_text(duration_cell(9000.0, ",")) == "9000 s (2,5 h)"


def test_the_estimate_of_a_refused_run_has_no_steps() -> None:
    rows = estimate_rows(RunEstimate(cells=10, metal_cells=2, memory_bytes=2_500_000), ",")
    assert (rows.cells, rows.metal_cells, rows.memory_mb) == ("10", "2", "2,5")
    assert (rows.time_steps, rows.time_step_s, rows.duration) == (MISSING, MISSING, None)


# --- the texts ----------------------------------------------------------------------------


def test_the_summary_in_polish_has_decimal_commas(
    unfinished: SolidificationRun, switcher: LanguageSwitcher
) -> None:
    switcher.set_language("pl")
    rows = solidification_rows(unfinished, language_decimal_point("pl"))
    lines = texts.summary_texts(rows)
    casting, riser = rows.bodies
    assert riser.solid_after is not None
    assert "," in riser.solid_after.seconds
    assert lines == [
        f"Nie cały metal zakrzepł: {rows.unfinished_percent} % nie zakrzepło do chwili 4,5 s.",
        f"Odlew: {casting.unfinished_percent} % niezakrzepłe na koniec symulacji, objętość 64 cm³",
        f"Nadlew (top): czas krzepnięcia {riser.solid_after.seconds} s, objętość 8 cm³",
        f"Nadlew (top) zakrzepł po {riser.solid_after.seconds} s, przed odlewem (część odlewu nie "
        "zakrzepła do końca symulacji, 4,5 s): od tej chwili niczego nie zasila.",
        f"Ostrzeżenia: {rows.warning_count}",
    ]


def test_the_summary_of_a_finished_run(
    solid: SolidificationRun, switcher: LanguageSwitcher
) -> None:
    rows = solidification_rows(solid)
    assert rows.solid_after is not None
    assert rows.last_place is not None
    x, y, z = rows.last_place.position_mm
    lines = texts.summary_texts(rows)
    assert lines[0] == f"All metal is solid after {rows.solid_after.seconds} s."
    assert lines[-2] == f"Last place to freeze (x; y; z): {x}; {y}; {z} mm (Casting)"
    switcher.set_language("pl")
    assert texts.summary_texts(rows)[-2] == (
        f"Miejsce, które krzepnie ostatnie (x; y; z): {x}; {y}; {z} mm (Odlew)"
    )


def test_a_body_without_a_voxel_has_no_time(
    solid: SolidificationRun, switcher: LanguageSwitcher
) -> None:
    casting, riser = solid.bodies
    empty = replace(riser, name="pin", volume_m3=0.0, last_solidification_time_s=None)
    rows = solidification_rows(replace(solid, bodies=(casting, riser, empty)))
    assert rows.bodies[2].solid_after is None
    assert rows.bodies[2].unfinished_percent is None
    assert texts.summary_texts(rows)[3] == "Riser (pin): no voxel, so no time"
    switcher.set_language("pl")
    assert texts.summary_texts(rows)[3].startswith("Nadlew (pin): brak wokseli")


@pytest.mark.parametrize("separate", [False, True])
@pytest.mark.parametrize(
    ("riser_s", "casting_s", "early"),
    [
        (1000.01, None, True),  # the end of the run, 1000.02 s, is the same with four digits
        (88.93, 96.09, True),
        (1000.01, 1000.02, True),  # the same with four digits
        (88.93, None, True),
        (999.99, None, True),
        (96.09, 96.09, False),
        (96.09 * (1.0 - 1e-12), 96.09, False),  # differs by the rounding only
        (120.0, 96.09, False),
        (None, 96.09, False),
        (None, None, False),
    ],
)
def test_a_riser_that_was_solid_before_the_casting_has_the_note_of_the_command(
    solid: SolidificationRun,
    switcher: LanguageSwitcher,
    riser_s: float | None,
    casting_s: float | None,
    early: bool,
    separate: bool,
) -> None:
    casting, riser = solid.bodies
    warning = AnalysisWarning(
        code="fictitious", message="FICTITIOUS.", quantity=SEPARATE_CASTINGS_QUANTITY
    )
    run = replace(
        solid,
        bodies=(
            replace(casting, last_solidification_time_s=casting_s),
            replace(riser, last_solidification_time_s=riser_s),
        ),
        result=replace(solid.result, end_time_s=1000.02),
        warnings=(*solid.warnings, *([warning] if separate else [])),
    )
    printed = solidification_lines(run, solidification_rows(run))
    for language in ("en", "pl"):
        switcher.set_language(language)
        notes = helpers.notes_of(printed, language)
        assert len(notes) == early
        rows = solidification_rows(run, language_decimal_point(language))
        lines = texts.summary_texts(rows)
        assert lines[3 : 3 + len(notes)] == notes  # right after the lines of the two bodies
        assert len(lines) == 5 + len(notes)


def test_a_stopped_run_says_so_first(
    stopped: SolidificationRun, switcher: LanguageSwitcher
) -> None:
    rows = solidification_rows(stopped)
    assert rows.stopped
    assert texts.summary_texts(rows)[0] == f"Stopped by the user at {rows.end.seconds} s."


def test_the_progress_the_estimate_and_the_stages(switcher: LanguageSwitcher) -> None:
    progress = progress_row(RunProgress(90.0, 600.0, 3, 20, 0.25, 12.5), ",")
    estimate = estimate_rows(
        RunEstimate(
            cells=10,
            metal_cells=2,
            memory_bytes=2_500_000,
            time_step_s=0.5,
            time_steps=4,
            duration_s=90.0,
        ),
        ",",
    )
    switcher.set_language("pl")
    assert texts.progress_text(progress) == (
        "Czas symulowany: 90 s (1,5 min). Zakrzepły metal: 25,0 %. "
        "Pozostały czas: najwyżej około 12,5 s."
    )
    assert texts.estimate_texts(estimate, may_end_earlier=True) == [
        "Woksele: 10, w tym metal: 2",
        "Pamięć: około 2,5 MB",
        "Czas obliczeń na tym komputerze: najwyżej około 90 s (1,5 min)",
    ]
    no_duration = dataclasses.replace(estimate, duration=None)
    assert len(texts.estimate_texts(no_duration, may_end_earlier=False)) == 2
    assert texts.stage_text(STAGE_GRID_GENERATION) == "Tworzenie siatki wokselowej..."
    switcher.set_language("en")
    assert texts.stage_text(STAGE_SOLIDIFICATION) == "Simulating the solidification..."
    assert texts.stage_text("a_later_stage") == "a_later_stage"
    assert texts.estimate_texts(estimate, may_end_earlier=False)[-1].startswith(
        "Duration on this computer: about "
    )
