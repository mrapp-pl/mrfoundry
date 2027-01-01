"""The HTML page of one solidification run and its section.

Every material and value is fictitious: round numbers that are not values of a real alloy, sand or
foundry, and source keys that name no real source. The numbers come from real runs of the workflow
on coarse grids; the tests check that the page shows them, not the physics.
"""

import dataclasses
import html
import math
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import AnalysisWarning
from mrfoundry.report.html import _BROWSER_PRINT_CSS, _CSS, _FOR_PRINT, _PRINT_CSS, _SCREEN_CSS
from mrfoundry.report.solidification_page import render_solidification_page
from mrfoundry.report.solidification_section import render_solidification_section
from mrfoundry.solid import (
    Adiabatic,
    Convection,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SymmetryPlane,
    Thermocouple,
)
from mrfoundry.workflow import create_project_from_import, import_casting_model
from mrfoundry.workflow.gating import SourcedValue
from mrfoundry.workflow.solidification import (
    RISER_COMPARISON_LIMITS,
    SEPARATE_CASTINGS_QUANTITY,
    BodyRole,
    MoldAssemblyBody,
    SolidificationInputs,
    SolidificationRun,
    compare_risers_with_casting,
    run_solidification,
)

RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
PDF = "\u202c"  # POP DIRECTIONAL FORMATTING
HOSTILE = f'</title></h1><script>alert(1)</script><img src="http://x.invalid/a">&\'{RLO}'
ESCAPED = html.escape(HOSTILE) + PDF
TODO = "TODO(source): no source recorded"
GIVEN = "given for this run"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

ALLOY, SAND, IRON = "fictitious_alloy", "fictitious_sand", "fictitious_chill"
UNITS = {
    "composition": "1",
    "density_solid_kg_per_m3": "kg/m3",
    "density_liquid_kg_per_m3": "kg/m3",
    "density_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "melting_temperature_k": "K",
    "liquidus_temperature_k": "K",
    "solidus_temperature_k": "K",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "enthalpy_j_per_kg": "J/kg",
    "solid_fraction": "1",
    "thermal_conductivity_w_per_m_k": "W/(m*K)",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
    "moisture_mass_fraction": "1",
}


def _entry(prop: str, value: float | dict[float, float], **extra: Any) -> dict[str, Any]:
    """A property whose source key is its own name, so that a test can tell the keys apart."""
    unit = UNITS[prop]
    common = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low" if prop.startswith("heat_transfer") else "medium",
        "origin": "literature",
        "source": {"bibtex_key": f"Fake_{prop}", "page": "7"},
        **extra,
    }
    if isinstance(value, dict):
        return {**common, "temperature_k": list(value), "values": list(value.values())}
    return {**common, "value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}


def _flat(value: float) -> dict[float, float]:
    return {200.0: value, 2500.0: value}


def _material(name: str, entries: Iterable[dict[str, Any]], **fields: Any) -> ResolvedMaterial:
    given = list(entries)
    model = Material.model_validate(
        {
            "id": name,
            "description": f"Fictitious {name}.",
            "properties": [entry for entry in given if "value" in entry],
            "tables": [entry for entry in given if "values" in entry],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def _alloy(*changes: dict[str, Any], model: str = "cp_latent") -> ResolvedMaterial:
    entries = [
        _entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
        _entry("thermal_conductivity_w_per_m_k", _flat(10.0)),
    ]
    if model == "cp_latent":
        entries += [
            _entry("specific_heat_j_per_kg_k", _flat(100.0)),
            _entry("latent_heat_j_per_kg", 5e4),
        ]
    fields: dict[str, Any] = {"reference_temperature_k": 200.0} if model == "enthalpy" else {}
    return _material(
        ALLOY,
        [*entries, *changes],
        kind="alloy",
        family="cast_steel",
        thermal_model=model,
        **fields,
    )


MELTING = _entry("melting_temperature_k", 800.0)


def _mold(name: str = SAND, *extra: dict[str, Any], **density: Any) -> ResolvedMaterial:
    return _material(
        name,
        [
            _entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0, **density),
            _entry("specific_heat_j_per_kg_k", _flat(100.0)),
            _entry("thermal_conductivity_w_per_m_k", _flat(10.0)),
            *extra,
        ],
        kind="mold",
    )


def _contact(mold_id: str = SAND, **extra: Any) -> ResolvedMaterial:
    return _material(
        f"contact_{mold_id}",
        [_entry("heat_transfer_coefficient_w_per_m2_k", 1000.0, **extra)],
        kind="interface",
        alloy_id=ALLOY,
        mold_id=mold_id,
    )


def _by_id(*materials: ResolvedMaterial) -> dict[str, ResolvedMaterial]:
    return {material.id: material for material in materials}


CUBE = t0.cube(0.04).mesh
LOW, HIGH = CUBE.bounds_m.tolist()


def _box(low: list[float], high: list[float]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh([((low[0], low[1], low[2]), (high[0], high[1], high[2]))])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


RISER_MESH = _box([LOW[0], LOW[1], HIGH[2]], [HIGH[0], HIGH[1], HIGH[2] + 0.06])
CHILL_MESH = _box([LOW[0], LOW[1], LOW[2] - 0.02], [HIGH[0], HIGH[1], LOW[2]])


def _inputs(**changes: Any) -> SolidificationInputs:
    given: dict[str, Any] = {
        "settings": RunSettings(end_time_s=500.0, stop_when_solid=True),
        "alloy_id": ALLOY,
        "sand_material": SAND,
        "pour_temperature_k": SourcedValue(1000.0, ("FakePour2000",)),
        "mold_temperature_k": SourcedValue(300.0, ("FakeMold2000",)),
        "sand_thickness_m": 0.02,
        "materials": _by_id(_alloy(MELTING), _mold(), _contact()),
        "spacing_m": 0.01,
    }
    return SolidificationInputs(**{**given, **changes})


def _assembly(riser: str = "feeder", chill: str = "plate", curve: str = "middle") -> dict[str, Any]:
    """A riser with an open top, a chill, conditions on the sides and a thermocouple."""
    return {
        "bodies": (
            MoldAssemblyBody(riser, BodyRole.RISER, RISER_MESH, open_top=True),
            MoldAssemblyBody(chill, BodyRole.CHILL, CHILL_MESH, IRON),
        ),
        "materials": _by_id(_alloy(MELTING), _mold(), _mold(IRON), _contact(), _contact(IRON)),
        "sand_thickness_m": ((0.02, 0.03), (0.02, 0.02), (0.04, 0.02)),
        "outer": OuterConditions(
            sides={
                Side.X_MIN: PrescribedTemperature(300.0),
                Side.Y_MIN: Adiabatic(),
                Side.Z_MAX: Convection(12.0, 295.0, "TODO(source)"),
            },
            open_metal=Convection(20.0, 295.0, "Fake air 2000"),
        ),
        "up": (0.0, 0.0, 1.0),
        "mold_above_open_top_m": 0.0,
        "thermocouples": (Thermocouple(curve, (0.001, 0.002, 0.003)),),
    }


@pytest.fixture(scope="module")
def simple() -> tuple[SolidificationInputs, SolidificationRun]:
    inputs = _inputs()
    return inputs, run_solidification(CUBE, inputs, now=NOW)


@pytest.fixture(scope="module")
def full() -> tuple[SolidificationInputs, SolidificationRun]:
    inputs = _inputs(**_assembly())
    return inputs, run_solidification(CUBE, inputs, now=NOW)


class _Rows(HTMLParser):
    """The cells of every table row as text; every tag must be closed."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.open: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ("br", "meta"):
            self.open.append(tag)
        if tag == "tr":
            self.rows.append([])
        if tag in ("td", "th"):
            self.rows[-1].append("")
        if tag == "br" and self.rows:
            self.rows[-1][-1] += " | "

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop() == tag

    def handle_data(self, data: str) -> None:
        if "td" in self.open or "th" in self.open:
            self.rows[-1][-1] += data


def _rows(fragment: str, label: str) -> list[list[str]]:
    parser = _Rows()
    parser.feed(fragment)
    parser.close()
    assert parser.open == []
    return [row[1:] for row in parser.rows if row and row[0] == label]


def _row(fragment: str, label: str) -> list[str]:
    (row,) = _rows(fragment, label)
    return row


def _page(inputs: SolidificationInputs, run: SolidificationRun, **changes: Any) -> str:
    given: dict[str, Any] = {
        "project_name": "Fictitious",
        "build_commit": "89abcdef01" * 4,
        "app_version": "1.2.3",
        **changes,
    }
    return render_solidification_page(inputs, run, **given)


# --- result -----------------------------------------------------------------------------


def test_the_result_is_that_of_the_run(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    out = render_solidification_section(inputs, run)
    casting, riser = run.bodies
    last_s = max(casting.last_solidification_time_s or 0.0, riser.last_solidification_time_s or 0.0)
    assert last_s > 0.0
    assert _row(out, "All metal solid at the end of the run") == ["yes"]
    assert _row(out, "Stopped before its end time by the user") == ["no"]
    for label, time_s in (
        ("Simulated time", run.result.end_time_s),
        ("Last metal solid after", last_s),
    ):
        assert _row(out, label)[0].startswith(f"{time_s:.6g} s")
        assert f'<th>{label}</th><td><span data-si="{time_s!r} s"' in out
    assert _row(out, "End time asked for") == ["500 s, or 8.33333 min"]
    for body, kind, volume in ((casting, "casting", "64 cm3"), (riser, "riser", "96 cm3")):
        time_s = body.last_solidification_time_s or 0.0
        (row,) = [row for row in _rows(out, body.name) if row[1].endswith("cm3")]
        assert row[:2] == [kind, volume]
        assert row[2].startswith(f"{time_s:.6g} s")
        assert row[3] == "0 cm3"
        assert f'data-si="{time_s!r} s"' in out
    assert "have not been compared with measured castings" in out


def test_the_last_place_to_freeze_is_the_voxel_with_the_latest_time(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    times = run.result.solidification_time_s
    grid = run.result.domain
    latest = max(time for time in times.ravel().tolist() if not math.isnan(time))
    cells = [
        (i, j, k)
        for i in range(grid.shape[0])
        for j in range(grid.shape[1])
        for k in range(grid.shape[2])
        if times[i, j, k] == latest
    ]
    out = render_solidification_section(inputs, run)
    (cell,) = re.findall(r"<th>Last place to freeze</th><td>(.*?)</td>", out)
    shown = [float(si) for si in re.findall(r'data-si="([^ ]*) m"', cell)]
    assert shown == [float(grid.centers_m(axis)[cells[0][axis]]) for axis in range(3)]
    # It lies in the riser, above the cube.
    assert shown[2] > HIGH[2]
    assert "of the body feeder, in model coordinates" in cell


def test_a_run_that_ended_too_early_says_so_everywhere(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs = _inputs(settings=RunSettings(end_time_s=1.0))
    run = run_solidification(CUBE, inputs, now=NOW)
    out = render_solidification_section(inputs, run)
    unknown = "not known: not all of it was solid at the end of the run"
    assert _row(out, "All metal solid at the end of the run") == [
        "no: the run ended before all metal was solid"
    ]
    assert _row(out, "Stopped before its end time by the user") == ["no"]
    assert _row(out, "Last metal solid after") == [unknown]
    assert _row(out, "Last place to freeze") == [unknown]
    assert _rows(out, "casting")[0][2] == unknown
    assert "a body that was solid can still melt again later" in out
    assert "can still melt again later" not in render_solidification_section(*simple)


def test_a_casting_that_is_solid_before_its_riser_does_not_make_all_metal_solid(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    casting_s, riser_s = (body.last_solidification_time_s for body in full[1].bodies)
    assert casting_s is not None
    assert riser_s is not None
    settings = RunSettings(end_time_s=(casting_s + riser_s) / 2)
    inputs = _inputs(**_assembly(), settings=settings)
    run = run_solidification(CUBE, inputs, now=NOW)
    casting, riser = run.bodies
    assert casting.last_solidification_time_s is not None
    assert riser.last_solidification_time_s is None
    out = render_solidification_section(inputs, run)
    unknown = "not known: not all of it was solid at the end of the run"
    assert _row(out, "All metal solid at the end of the run") == [
        "no: the run ended before all metal was solid"
    ]
    assert _row(out, "Last metal solid after") == [unknown]
    assert _row(out, "Last place to freeze") == [unknown]
    assert _rows(out, "casting")[0][2] == f"{casting.last_solidification_time_s:.6g} s"
    assert _rows(out, "feeder")[0][2] == unknown


def test_a_stopped_run_says_so() -> None:
    inputs = _inputs()
    run = run_solidification(CUBE, inputs, stop_requested=lambda: True, now=NOW)
    out = render_solidification_section(inputs, run)
    assert _row(out, "Stopped before its end time by the user") == ["yes"]
    assert _row(out, "All metal solid at the end of the run")[0].startswith("no")


def test_a_body_without_a_voxel_has_no_time(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    empty = dataclasses.replace(
        run.bodies[1], volume_m3=0.0, unfinished_volume_m3=0.0, last_solidification_time_s=None
    )
    out = render_solidification_section(
        inputs, dataclasses.replace(run, bodies=(run.bodies[0], empty))
    )
    assert ["riser", "0 cm3", "not known: the body has no voxel", "0 cm3"] in _rows(out, "feeder")


# --- the risers, the casting on the grid and the thermocouples ------------------------------


EARLY = "Solid before the casting:"


def _with_times(
    run: SolidificationRun, casting_s: float | None, *risers_s: float | None
) -> SolidificationRun:
    """``run`` with other times and as many risers as there are times for them."""
    casting, riser = run.bodies
    bodies = (
        dataclasses.replace(casting, last_solidification_time_s=casting_s),
        *(
            dataclasses.replace(riser, name=f"riser {number}", last_solidification_time_s=time_s)
            for number, time_s in enumerate(risers_s, 1)
        ),
    )
    return dataclasses.replace(run, bodies=bodies)


def test_a_riser_that_was_solid_before_the_casting_is_named(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    early = _with_times(run, 5.0, 3.0, 5.0, 7.0, None, 4.5)
    out = render_solidification_section(inputs, early)
    result = out[out.index("<h3>Result</h3>") : out.index("<h3>Warnings (")]
    lines = [
        comparison.describe_early()
        for comparison in compare_risers_with_casting(early.bodies, run.result.end_time_s)
    ]
    expected = [line for line in lines if line is not None]
    assert len(expected) == 2
    assert "'riser 1' was solid after 3 s, before the casting (5 s)" in expected[0]
    assert [html.unescape(line) for line in re.findall(r"<li>(.*?)</li>", result)] == expected
    assert EARLY in result
    assert html.escape(RISER_COMPARISON_LIMITS) in result


def test_a_riser_is_named_when_the_casting_was_not_solid_at_the_end(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    out = html.unescape(render_solidification_section(inputs, _with_times(run, None, 3.0)))
    line = re.findall(r"part of it not solid at the end of the run, (\S+) s\)", out)
    assert [float(end_s) for end_s in line] == [float(f"{run.result.end_time_s:.4g}")]


def test_a_riser_that_was_not_solid_before_the_casting_is_not_named(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    assert EARLY not in render_solidification_section(inputs, run)
    assert EARLY not in render_solidification_section(inputs, _with_times(run, 5.0, 5.0, None))


def test_the_line_of_an_early_riser_says_that_the_castings_are_separate(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    early = _with_times(run, 5.0, 3.0)
    text = "the casting that this riser feeds may have been solid first"
    assert text not in render_solidification_section(inputs, early)
    warning = AnalysisWarning(code="out_of_range", message="m", quantity=SEPARATE_CASTINGS_QUANTITY)
    separate = dataclasses.replace(early, warnings=(*early.warnings, warning))
    assert text in render_solidification_section(inputs, separate)


def test_the_casting_on_the_grid_is_compared_with_its_model(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    volume_m3 = run.bodies[0].volume_m3
    for model_m3, percent in (
        (volume_m3 / 1.086, "+8.6 %"),
        (volume_m3 / 0.95, "-5.0 %"),
        (volume_m3, "+0.0 %"),
        (volume_m3 * (1.0 + 1e-9), "+0.0 %"),
    ):
        out = render_solidification_section(inputs, run, model_volume_m3=model_m3)
        # Without the riser, which stands on the casting and is as wide.
        assert _row(out, "Size of its voxels") == ["x 40 mm, y 40 mm, z 40 mm"]
        assert _row(out, "Volume of its voxels") == ["64 cm3"]
        assert f'<th>Volume of the model</th><td><span data-si="{model_m3!r} m3"' in out
        assert _row(out, "Difference from the volume of the model") == [percent]
        assert f'data-si="{(volume_m3 - model_m3) / model_m3!r}"' in out


def test_the_size_of_separate_castings_has_the_gap_between_them() -> None:
    first, second = ((0.0, 0.0, 0.0), (0.02, 0.04, 0.04)), ((0.06, 0.0, 0.0), (0.1, 0.04, 0.04))
    mesh = t0.boxes_union_mesh([first, second])
    castings = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    inputs = _inputs(settings=RunSettings(end_time_s=1.0))
    out = render_solidification_section(inputs, run_solidification(castings, inputs, now=NOW))
    assert _row(out, "Size of its voxels") == ["x 100 mm, y 40 mm, z 40 mm"]
    assert _row(out, "Volume of its voxels") == ["96 cm3"]


def test_the_metal_that_the_run_counts_stands_beside_the_volume_of_the_voxels() -> None:
    inputs = _inputs(settings=RunSettings(end_time_s=1.0), spacing_m=0.005)
    run = run_solidification(t0.sphere(0.021).mesh, inputs, now=NOW)
    out = render_solidification_section(inputs, run)
    [voxels] = _row(out, "Volume of its voxels")
    counted = f'data-si="{run.bodies[0].volume_m3!r} m3"'
    assert voxels != _row(out, "Volume that the run counts")[0]
    # The table of the bodies has the same volume, under the same name.
    assert "<th>Volume that the run counts</th><th>Last voxel solid after</th>" in out
    assert out.count(counted) == 2


@pytest.mark.parametrize("model_m3", [None, 0.0, -1e-6, math.nan])
def test_a_model_volume_that_is_not_known_is_named(
    simple: tuple[SolidificationInputs, SolidificationRun], model_m3: float | None
) -> None:
    out = _page(*simple, model_volume_m3=model_m3)
    reason = "" if model_m3 is None else ": the surface of the model gives no positive volume"
    assert _row(out, "Volume of the model") == [f"not known{reason}"]
    assert _row(out, "Difference from the volume of the model") == ["not known"]
    assert _row(out, "Volume of its voxels") == ["64 cm3"]


def test_a_thermocouple_has_its_highest_and_its_last_temperature(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    (record,) = run.result.thermocouples
    # The highest and the lowest value are inside the curve, so that neither end can pass for them.
    curve = record.temperature_k.copy()
    curve[1], curve[2] = 1010.5, 290.0
    changed = dataclasses.replace(record, temperature_k=curve, interpolated=False)
    run = dataclasses.replace(run, result=dataclasses.replace(run.result, thermocouples=(changed,)))
    last_k = float(curve[-1])
    assert last_k < 1000.0
    out = render_solidification_section(inputs, run)
    headers = _row(out, "Thermocouple")
    assert headers[3:] == ["Highest temperature", "Temperature at the end of the run"]
    assert _row(out, "middle")[2:] == [
        "from whole voxels, because another material is near",
        "737.35 degC",
        f"{last_k - 273.15:.6g} degC",
    ]
    assert 'data-si="1010.5 K"' in out
    assert f'data-si="{last_k!r} K"' in out


def test_every_warning_of_the_run_is_shown(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    assert run.warnings
    more = AnalysisWarning(code="not_watertight", message="fictitious <body>", quantity="import")
    out = render_solidification_section(
        inputs, dataclasses.replace(run, warnings=(more, *run.warnings))
    )
    assert f"<h3>Warnings ({len(run.warnings) + 1})</h3>" in out
    for warning in (more, *run.warnings):
        assert html.escape(warning.message, quote=True) in out


@pytest.mark.parametrize("for_print", [False, True])
def test_the_result_comes_before_the_warnings_of_many_bodies(
    full: tuple[SolidificationInputs, SolidificationRun], for_print: bool
) -> None:
    """The warnings of many bodies fill pages; what stands before them has a fixed length."""
    inputs, run = full
    many = tuple(
        AnalysisWarning(
            code="out_of_range",
            message=f"body 'riser {number}': fictitious thin sections",
            quantity="thin_section_fraction",
            value=number / 100.0,
        )
        for number in range(1, 27)
    )
    page = _page(
        inputs, dataclasses.replace(_with_times(run, 5.0, 3.0), warnings=many), for_print=for_print
    )
    marks = [
        "have not been compared with measured castings",
        "<h3>Result</h3>",
        "<strong>This run has 26 warnings.</strong> Read the result with them: they are in full "
        'after the result, under "Warnings (26)".',
        "All metal solid at the end of the run",
        "Stopped before its end time by the user",
        "Last metal solid after",
        EARLY,
        html.escape(RISER_COMPARISON_LIMITS),
        "<h3>Warnings (26)</h3>",
        *(html.escape(warning.message) for warning in many),
        "<h3>Metal bodies</h3>",
    ]
    places = [page.index(mark) for mark in marks]
    assert places == sorted(places)
    assert [page.count(mark) for mark in marks] == [1] * len(marks)


def test_one_warning_and_none_are_counted_too(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = full
    warning = AnalysisWarning(code="out_of_range", message="m")
    out = render_solidification_section(inputs, dataclasses.replace(run, warnings=(warning,)))
    assert (
        "<strong>This run has 1 warning.</strong> Read the result with it: it is in full after "
        'the result, under "Warnings (1)".'
    ) in out
    assert "<h3>Warnings (1)</h3>" in out
    out = render_solidification_section(inputs, dataclasses.replace(run, warnings=()))
    assert "This run has" not in out
    assert out.count("No warnings.") == 1
    assert out.index("No warnings.") < out.index("All metal solid at the end of the run")


# --- inputs -----------------------------------------------------------------------------


def test_every_input_is_shown_with_its_source(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    out = render_solidification_section(*full)
    assert _row(out, "Alloy") == [ALLOY, GIVEN]
    assert _row(out, "Molding sand") == [SAND, GIVEN]
    assert _row(out, "Pouring temperature") == ["726.85 degC", f"FakePour2000 ({GIVEN})"]
    assert '<span data-si="1000.0 K" title="1000.0 K">726.85 degC</span>' in out
    assert _row(out, "Mold temperature before pouring") == [
        "26.85 degC",
        f"FakeMold2000 ({GIVEN})",
    ]
    assert _row(out, "Sand thickness asked for") == [
        "minimum x: 20 mm, maximum x: 30 mm, minimum y: 20 mm, maximum y: 20 mm, "
        "minimum z: 40 mm, maximum z: 20 mm",
        GIVEN,
    ]
    assert _row(out, "Mold height above the highest open top") == ["0 mm", GIVEN]
    assert _row(out, "Upward direction") == ["(0.0, 0.0, 1.0) in model coordinates", GIVEN]
    assert _row(out, "Materials from")[0] == f"{GIVEN}; no foundry profile was used"
    assert _row(out, "Voxel size asked for") == ["10 mm", GIVEN]
    assert _row(out, "End time") == ["500 s, or 8.33333 min", GIVEN]
    assert _row(out, "Stop when all metal is solid") == ["yes", GIVEN]
    kinds = [row[:3] for row in _rows(out, "feeder") if len(row) == 5 and row[2] in ("yes", "no")]
    assert kinds == [["riser", ALLOY, "yes"]]
    assert _row(out, "plate")[:4] == ["chill", IRON, "no", "x 40 mm, y 40 mm, z 20 mm"]
    assert [row[3] for row in _rows(out, "feeder") if len(row) == 5] == [
        "x 40 mm, y 40 mm, z 60 mm"
    ]
    assert "The model files of the bodies besides the casting are not known" in out
    assert _row(out, "minimum x") == ["held at 26.85 degC", GIVEN]
    assert _row(out, "maximum x") == ["not given: no heat passes", "the default of the program"]
    assert _row(out, "minimum y") == ["no heat passes", GIVEN]
    assert _row(out, "maximum z") == [
        "heat transfer coefficient 12.0 W/(m2*K) to an environment at 21.85 degC",
        f"coefficient: {TODO}; temperature: {GIVEN}",
    ]
    assert _row(out, "open metal surfaces")[1] == (
        f"coefficient: Fake air 2000; temperature: {GIVEN}"
    )
    assert _row(out, "mold beside the shaft above an open top") == [
        "not given: no heat passes",
        "the default of the program",
    ]
    assert _row(out, "middle")[:3] == ["x 1 mm, y 2 mm, z 3 mm", ALLOY, "between voxel centers"]


def test_an_input_that_was_not_given_is_named(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    out = render_solidification_section(*simple)
    for label in (
        "Mold height above the highest open top",
        "Upward direction",
        "Mold type",
        "Thinnest wall given",
        "Output times",
        "Time step asked for",
        "Safety factor of the time step",
    ):
        assert _row(out, label)[0].startswith("not "), label
    assert "No thermocouple was given." in out
    assert _row(out, "open metal surfaces")[0] == "not given"
    assert _rows(out, "mold beside the shaft above an open top") == []
    assert "besides the casting are not known" not in out


def test_a_casting_with_an_open_top_and_no_mold_height_is_named() -> None:
    inputs = _inputs(
        open_casting_top=True,
        up=(0.0, 0.0, 1.0),
        outer=OuterConditions(open_metal=Adiabatic()),
    )
    run = run_solidification(CUBE, inputs, now=NOW)
    out = render_solidification_section(inputs, run)
    (casting,) = [row for row in _rows(out, "casting") if len(row) == 5]
    assert casting[:3] == ["casting", ALLOY, "yes"]
    assert _row(out, "Mold height above the highest open top") == [
        "not given: the sand thickness was used",
        "—",
    ]
    assert _row(out, "Upward direction") == ["(0.0, 0.0, 1.0) in model coordinates", GIVEN]
    with pytest.raises(ValueError, match="open_top differs"):
        render_solidification_section(dataclasses.replace(inputs, open_casting_top=False), run)


def test_a_missing_source_reads_todo() -> None:
    inputs = _inputs(
        settings=RunSettings(end_time_s=1.0),
        pour_temperature_k=SourcedValue(1000.0, ()),
        materials=_by_id(_alloy(MELTING), _mold(source="TODO(source)"), _contact()),
    )
    out = render_solidification_section(inputs, run_solidification(CUBE, inputs, now=NOW))
    assert _row(out, "Pouring temperature")[1] == f"{TODO} ({GIVEN})"
    densities = [row[1] for row in _rows(out, "solid density")]
    assert [TODO in source for source in densities] == [False, True]


def test_a_measurement_without_a_key_shows_its_record() -> None:
    measured: dict[str, Any] = {
        "origin": "foundry_measurement",
        "source": None,
        "method": "fictitious method",
        "instrument": "fictitious <instrument>",
        "date": "2026-01-31",
        "sample_reference": "sample 1",
    }
    inputs = _inputs(
        settings=RunSettings(end_time_s=1.0),
        materials=_by_id(_alloy(MELTING), _mold(**measured), _contact()),
    )
    out = render_solidification_section(inputs, run_solidification(CUBE, inputs, now=NOW))
    assert _rows(out, "solid density")[1][1] == (
        "no source key | foundry measurement, medium confidence, public data; "
        "method: fictitious method; instrument: fictitious <instrument>; sample: sample 1; "
        "date: 2026-01-31"
    )


@pytest.mark.parametrize(
    ("alloy", "not_used", "only_checked"),
    [
        (
            _alloy(
                MELTING,
                _entry("liquidus_temperature_k", 800.0),
                _entry("density_liquid_kg_per_m3", 900.0, at_temperature_k=900.0),
                _entry("density_kg_per_m3", _flat(1000.0)),
                _entry("composition", 0.1, element="C"),
            ),
            {"density_liquid_kg_per_m3", "density_kg_per_m3", "composition"},
            {"liquidus_temperature_k"},
        ),
        (
            _alloy(
                _entry(
                    "solid_fraction",
                    {200.0: 1.0, 750.0: 1.0, 850.0: 0.0, 2500.0: 0.0},
                    basis="volume",
                ),
                _entry("density_liquid_kg_per_m3", 900.0, at_temperature_k=900.0),
                _entry("solidus_temperature_k", 750.0),
            ),
            set(),
            {"solidus_temperature_k"},
        ),
        (
            _alloy(
                _entry("enthalpy_j_per_kg", {200.0: 0.0, 750.0: 55e3, 850.0: 115e3, 2500.0: 280e3}),
                _entry("liquidus_temperature_k", 850.0),
                _entry("solidus_temperature_k", 750.0),
                model="enthalpy",
            ),
            set(),
            set(),
        ),
    ],
    ids=["melting", "fraction", "enthalpy"],
)
def test_the_material_values_are_those_the_solver_used(
    alloy: ResolvedMaterial, not_used: set[str], only_checked: set[str]
) -> None:
    """The solver gives the source keys of what it used; here every property has its own key."""
    inputs = _inputs(
        settings=RunSettings(end_time_s=1.0), materials=_by_id(alloy, _mold(), _contact())
    )
    run = run_solidification(CUBE, inputs, now=NOW)
    out = render_solidification_section(inputs, run)
    (table,) = re.findall(rf"<h4><code>{ALLOY}</code>: alloy</h4>(.*?)<h4>", out, re.S)
    shown = set(re.findall(r"<code>Fake_(\w+)</code>", table))
    given = {resolved.entry.prop for resolved in alloy.entries.values()}
    keys = {key.removeprefix("Fake_") for key in run.result.source_keys}
    checked = set(re.findall(r"\(only checked\)</td>.*?<code>Fake_(\w+)</code>", table))
    assert checked == only_checked
    assert shown == given - not_used
    assert shown - checked == (given & keys) - only_checked
    # The rest is named, with the element of a composition.
    noted = re.findall(r"Also given, but not used: (.*?)\.</p>", table)
    names = set(re.findall(r"<code>(\w+)(?: C)?</code>", noted[0] if noted else ""))
    assert names == not_used


def test_the_moisture_of_the_sand_is_shown_as_checked() -> None:
    """A dry sand switches off a warning, so the solver counts its source."""
    dry = _entry("moisture_mass_fraction", 0.0)
    assembly = _assembly()
    assembly["materials"][SAND] = _mold(SAND, dry)
    assembly["materials"][IRON] = _mold(IRON, dry)
    inputs = _inputs(**assembly, settings=RunSettings(end_time_s=1.0))
    run = run_solidification(CUBE, inputs, now=NOW)
    assert "Fake_moisture_mass_fraction" in run.source_keys
    out = render_solidification_section(inputs, run)
    assert _row(out, "moisture, mass fraction (only checked)")[0] == "0.0"
    assert out.count("Also given, but not used: <code>moisture_mass_fraction</code>") == 1


def test_a_foundry_value_and_a_draft_profile_are_named(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = simple
    recorded = run.result.provenance["materials"]
    changed = [
        {
            **given,
            "entries": [
                {**entry, "layer": "user", "overrides": entry} for entry in given["entries"]
            ],
        }
        for given in recorded
    ]
    run = dataclasses.replace(
        run,
        result=dataclasses.replace(
            run.result, provenance={**run.result.provenance, "materials": changed}
        ),
        provenance={**run.provenance, "profile": {"id": "fake", "revision": 3, "draft": True}},
    )
    out = render_solidification_section(inputs, run)
    entries = sum(len(given["entries"]) for given in recorded)
    text = "data of the foundry or the user, in place of a public value"
    assert out.count(text) == entries
    assert _row(out, "Materials from")[0].endswith("foundry profile fake revision 3, a draft")


def test_a_cut_casting_is_named_and_the_settings_are_shown(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    middle = [(low + high) / 2 for low, high in zip(LOW, HIGH, strict=True)]
    half = _box([middle[0], LOW[1], LOW[2]], HIGH)
    inputs = _inputs(
        settings=RunSettings(
            end_time_s=100.0, output_times_s=(1.0, 90.0), time_step_s=0.05, stop_when_solid=True
        ),
        sand_thickness_m=((0.0, 0.02), (0.02, 0.02), (0.02, 0.02)),
        outer=OuterConditions(sides={Side.X_MIN: SymmetryPlane()}),
        thinnest_wall_m=0.02,
        mold_type="green_sand",
    )
    run = run_solidification(half, inputs, now=NOW)
    out = render_solidification_section(inputs, run)
    whole = render_solidification_section(*simple)
    for note in (
        "plane of symmetry: the volumes are those of the part",
        "plane of symmetry: the size and the volumes are those of the part",
    ):
        assert note in out
        assert note not in whole
    assert _row(out, "Size of its voxels") == ["x 20 mm, y 40 mm, z 40 mm"]
    assert _row(out, "minimum x") == ["plane of symmetry", GIVEN]
    assert _row(out, "Output times") == [
        "1 s, 90 s (those after the end of the run were not reached)",
        GIVEN,
    ]
    assert _row(out, "Time step asked for") == ["0.05 s", GIVEN]
    assert _row(out, "Safety factor of the time step")[0].startswith("not used")
    assert _row(out, "Thinnest wall given") == ["20 mm", GIVEN]
    assert _row(out, "Thinnest wall of the casting") == ["20 mm (given)"]
    assert _row(out, "Mold type") == ["green_sand", GIVEN]
    assert _row(out, "Voxels that were solid and melted again") == [str(run.result.remelted_cells)]
    remelted = dataclasses.replace(run, result=dataclasses.replace(run.result, remelted_cells=5))
    out = render_solidification_section(inputs, remelted)
    assert _row(out, "Voxels that were solid and melted again") == ["5"]


def test_the_output_times_are_running_text_for_print_too() -> None:
    times_s = (0.25, 1.0 / 3.0, 1.0, 400.0)
    settings = RunSettings(end_time_s=500.0, output_times_s=times_s, stop_when_solid=True)
    inputs = _inputs(settings=settings)
    run = run_solidification(CUBE, inputs, now=NOW)
    assert 1.0 < run.result.end_time_s < 400.0
    later = "(those after the end of the run were not reached)"
    # The exact value only where another number is shown; a unit stays with its number.
    page = _page(inputs, run, for_print=True)
    assert _row(page, "Output times")[0] == (
        f"0.25\xa0s, 0.333333\xa0s (0.3333333333333333\xa0s), 1\xa0s, 400\xa0s {later}"
    )
    screen = _page(inputs, run)
    assert _row(screen, "Output times")[0] == f"0.25 s, 0.333333 s, 1 s, 400 s {later}"
    assert 'data-si="0.3333333333333333 s"' in screen
    # A list with positions keeps one value for each line.
    assert _row(page, "Sand thickness asked for")[0].count(" | ") == 5


@pytest.mark.parametrize(
    ("changes", "name"),
    [
        ({"up": (0.0, 0.0, -1.0)}, "up"),
        ({"mold_above_open_top_m": 0.01}, "mold_above_open_top_m"),
        ({"bodies": ()}, "open_top"),
    ],
)
def test_the_inputs_of_another_open_top_are_refused(
    full: tuple[SolidificationInputs, SolidificationRun], changes: dict[str, Any], name: str
) -> None:
    inputs, run = full
    # The length of the direction does not matter.
    render_solidification_section(dataclasses.replace(inputs, up=(0.0, 0.0, 3.0)), run)
    with pytest.raises(ValueError, match=f"{name} differs"):
        render_solidification_section(dataclasses.replace(inputs, **changes), run)


def test_the_safety_factor_of_the_run_is_accepted_and_another_one_is_not() -> None:
    inputs = _inputs(settings=RunSettings(end_time_s=1.0, safety_factor=0.3))
    run = run_solidification(CUBE, inputs, now=NOW)
    out = render_solidification_section(inputs, run)
    assert _row(out, "Safety factor of the time step") == ["0.3", GIVEN]
    other = dataclasses.replace(inputs, settings=RunSettings(end_time_s=1.0, safety_factor=0.4))
    with pytest.raises(ValueError, match=r"settings\.safety_factor differs"):
        render_solidification_section(other, run)


def test_a_material_value_has_its_unit_range_and_origin(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    out = render_solidification_section(*simple)
    literature = "literature, medium confidence, public data"
    assert _rows(out, "solid density")[0] == [
        "1000.0 kg/m3 at 26.85 degC",
        f"Fake_density_solid_kg_per_m3 (page: 7) | {literature}",
        "[0.0, inf] kg/m3",
    ]
    assert _rows(out, "specific heat")[0] == [
        "200.0 K: 100.0 J/(kg*K); 2500.0 K: 100.0 J/(kg*K)",
        f"Fake_specific_heat_j_per_kg_k (page: 7) | {literature}",
        "from 200.0 K to 2500.0 K",
    ]
    assert _row(out, "melting temperature")[0] == "526.85 degC"
    assert f"contact of {ALLOY} with {SAND}</h4>" in out


def test_the_grid_and_the_time_step_are_those_of_the_run(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = simple
    out = render_solidification_section(inputs, run)
    step = run.result.time_step
    assert _row(out, "Voxel size") == ["x 10 mm, y 10 mm, z 10 mm"]
    assert _row(out, "Voxel size set by") == [GIVEN]
    assert _row(out, "Voxels along x, y and z, with the mold") == ["8 x 8 x 8"]
    assert _row(out, "Voxels in all") == ["512"]
    assert _row(out, "Metal voxels") == ["64"]
    assert _row(out, "Sand in whole voxels")[0].startswith("minimum x: 2, maximum x: 2")
    assert _row(out, "Time step") == [
        f"{step.time_step_s:.6g} s; the last one can be shorter",
    ]
    assert f'data-si="{step.limit_s!r} s"' in out
    assert _row(out, "Time step over the step limit") == [f"{step.safety_factor:.6g}"]
    assert _row(out, "Steps taken") == [str(step.step_count)]
    for sentence in run.result.assumptions:
        assert html.escape(sentence, quote=True) in out


def test_an_estimated_wall_has_its_uncertainty(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = simple
    for uncertainty_m, shown in (
        (0.002, "40.0 mm \N{PLUS-MINUS SIGN} 2.0 mm (estimated)"),
        (None, "40 mm (estimated, uncertainty not known)"),
    ):
        generation = {
            **run.provenance["grid"]["generation"],
            "thinnest_wall_m": 0.04,
            "thinnest_wall_source": "estimated",
            "thinnest_wall_uncertainty_m": uncertainty_m,
        }
        provenance = {**run.provenance, "grid": {"generation": generation}}
        out = render_solidification_section(inputs, dataclasses.replace(run, provenance=provenance))
        assert _row(out, "Thinnest wall of the casting") == [shown]
        assert ('data-si="0.002 m"' in out) == (uncertainty_m is not None)


def test_a_wall_that_was_not_found_and_a_step_without_a_limit_are_named(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    inputs, run = simple
    generation = {
        **run.provenance["grid"]["generation"],
        "thinnest_wall_m": None,
        "voxels_across_thinnest_wall": None,
    }
    step = dataclasses.replace(
        run.result.time_step, limit_s=math.inf, safety_factor=0.0, limiting_material=None
    )
    changed = dataclasses.replace(
        run,
        provenance={**run.provenance, "grid": {"generation": generation}},
        estimate=dataclasses.replace(run.estimate, metal_cells=None),
        result=dataclasses.replace(run.result, time_step=step),
    )
    out = render_solidification_section(inputs, changed)
    assert _row(out, "Thinnest wall of the casting")[0].startswith("not known")
    assert _row(out, "Voxels across the thinnest wall") == ["not known"]
    assert _row(out, "Metal voxels") == ["not known"]
    assert _row(out, "Step limit") == ["none: no heat can flow"]
    assert _row(out, "Time step over the step limit") == ["not applicable"]
    assert _row(out, "Material that sets the step limit") == ["none"]
    assert "inf s" not in out


@pytest.mark.parametrize(
    ("changes", "name"),
    [
        ({"alloy_id": "other"}, "alloy_id"),
        ({"sand_material": "other"}, "sand_material"),
        ({"sand_thickness_m": 0.03}, "sand_thickness_m"),
        ({"pour_temperature_k": SourcedValue(1001.0, ("FakePour2000",))}, "pour_temperature_k"),
        ({"mold_temperature_k": None}, "mold_temperature_k"),
        ({"spacing_m": None}, "spacing_m"),
        ({"materials": None}, "materials"),
        ({"pour_temperature_k": SourcedValue(1000.0, ("Other2000",))}, "pour_temperature_k"),
        ({"mold_type": "other"}, "mold_type"),
        ({"thinnest_wall_m": 0.04}, "thinnest_wall_m"),
        ({"settings": RunSettings(end_time_s=2.0)}, "settings.end_time_s"),
        ({"settings": RunSettings(end_time_s=500.0)}, "settings.stop_when_solid"),
        (
            {"settings": RunSettings(500.0, output_times_s=(1.0,), stop_when_solid=True)},
            "settings.output_times_s",
        ),
        (
            {"settings": RunSettings(500.0, time_step_s=0.01, stop_when_solid=True)},
            "settings.time_step_s",
        ),
        ({"outer": OuterConditions({Side.X_MIN: Adiabatic()})}, "outer"),
        ({"thermocouples": (Thermocouple("a", (0.0, 0.0, 0.0)),)}, "thermocouples"),
        ({"bodies": (MoldAssemblyBody("a", BodyRole.RISER, RISER_MESH),)}, "bodies"),
        ({"metal_contents": False}, "metal_contents"),
    ],
)
def test_the_inputs_of_another_run_are_refused(
    simple: tuple[SolidificationInputs, SolidificationRun], changes: dict[str, Any], name: str
) -> None:
    inputs, run = simple
    with pytest.raises(ValueError, match=f"{re.escape(name)} differs"):
        _page(dataclasses.replace(inputs, **changes), run, for_print=True)
    assert not _FOR_PRINT.get()


# --- page -------------------------------------------------------------------------------


def test_the_page_is_a_complete_document_that_loads_nothing(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    page = _page(*full)
    assert page.startswith('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">\n')
    assert page.endswith("</body></html>\n")
    assert "<title>Fictitious - mrFOUNDRY solidification simulation</title>" in page
    assert f"<style>{_CSS}{_SCREEN_CSS}{_BROWSER_PRINT_CSS}</style>" in page
    assert page.count(render_solidification_section(*full)) == 1
    assert "This page is not part of the project report" in page
    assert not re.search(r"<(script|link|img|iframe|object|embed|base)\b", page)
    assert not re.search(r"\b(src|href)\s*=|url\(|@import|https?:", page)
    assert _row(page, "Build commit") == ["89abcdef01" * 4]
    assert _row(page, "App version (mrf-app)") == ["1.2.3"]
    assert _row(page, "Run prepared at") == ["2026-12-24T12:00:00+00:00"]
    assert page == _page(*full)


def test_the_model_file_comes_from_the_run_of_a_project(tmp_path: Path) -> None:
    stl, path = tmp_path / "part.stl", tmp_path / "part.mrcast"
    mesh = CUBE.to_trimesh()
    mesh.vertices = mesh.vertices * 1000.0
    mesh.export(stl, file_type="stl")
    registry = ReaderRegistry([StlReader()])
    imported = import_casting_model(stl, "mm", registry=registry, now=NOW)
    create_project_from_import(imported, path, now=NOW)
    inputs = _inputs(settings=RunSettings(end_time_s=1.0))
    run = run_solidification(path, inputs, registry=registry, now=NOW)
    page = _page(inputs, run, model_unit_assumed=True)
    assert _row(page, "Model file") == ["input/part.stl"]
    # The import of the run read the copy in the project, so its name is not the original one.
    assert _row(page, "Original file name") == ["not known"]
    named = _page(inputs, run, model_source_file="Cz\u0119\u015b\u0107 1.stl")
    assert _row(named, "Original file name") == ["Cz\u0119\u015b\u0107 1.stl"]
    assert _row(named, "Model file") == ["input/part.stl"]
    assert _row(page, "Model file SHA-256") == [imported.sha256]
    assert _row(page, "Input length unit") == [
        "mm, assumed (scale to meters 0.001 m per original unit)"
    ]
    given = _page(inputs, run, model_unit_assumed=False, model_sha256=imported.sha256)
    assert "assumed" not in _row(given, "Input length unit")[0]
    assert "not stated here whether" in _row(_page(inputs, run), "Input length unit")[0]
    assert _page(inputs, run, model_sha256=imported.sha256.upper()) == _page(inputs, run)
    without = dataclasses.replace(inputs, alloy_id=None)
    assert _row(_page(without, run), "Alloy") == [ALLOY, "from the project"]
    with pytest.raises(ValueError, match="another model file: sha256 differs"):
        _page(inputs, run, model_sha256="f" * 64)


def test_a_model_file_that_nobody_knows_is_named_as_not_known(
    simple: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    page = _page(*simple)
    for label in ("Model file", "Original file name", "Model file SHA-256", "Input length unit"):
        assert _row(page, label) == ["not known"]
    page = _page(
        *simple,
        model_path="part.stl",
        model_sha256="a" * 64,
        model_length_unit="cm",
        model_scale_to_m=0.01,
        model_unit_assumed=False,
    )
    assert _row(page, "Model file SHA-256") == ["a" * 64]
    assert _row(page, "Input length unit") == ["cm (scale to meters 0.01 m per original unit)"]
    for assumed, words in ((True, "cm, assumed"), (False, "cm")):
        page = _page(*simple, model_length_unit="cm", model_unit_assumed=assumed)
        assert _row(page, "Input length unit") == [f"{words} (scale to meters not known)"]


def test_hostile_text_is_escaped() -> None:
    names = [f"{HOSTILE}{number}" for number in range(3)]
    assembly = _assembly(*names)
    assembly["outer"] = OuterConditions(open_metal=Convection(20.0, 295.0, HOSTILE))
    hostile = {"reason": HOSTILE, "origin": "default", "confidence": "low"}
    assembly["materials"][SAND] = _mold(**hostile, notes=HOSTILE)
    inputs = _inputs(
        **assembly,
    )
    inputs = dataclasses.replace(inputs, settings=RunSettings(end_time_s=1.0))
    run = run_solidification(CUBE, inputs, now=NOW)
    more = AnalysisWarning(code=HOSTILE, message=HOSTILE, quantity=HOSTILE)
    materials = [{**given, "description": HOSTILE} for given in run.result.provenance["materials"]]
    provenance = {**run.result.provenance, "materials": materials}
    run = dataclasses.replace(
        run,
        warnings=(more, *run.warnings),
        source_keys=(HOSTILE,),
        result=dataclasses.replace(run.result, provenance=provenance),
        provenance={
            **run.provenance,
            "profile": {"id": HOSTILE, "revision": 1, "draft": True},
        },
    )
    for for_print in (False, True):
        page = _page(
            inputs,
            run,
            for_print=for_print,
            project_name=HOSTILE,
            build_commit=HOSTILE,
            app_version=HOSTILE,
            model_path=HOSTILE,
            model_source_file=HOSTILE,
            model_sha256=HOSTILE,
            model_length_unit=HOSTILE,
            model_scale_to_m=0.001,
        )
        assert not re.search(r"<(script|img)", page)
        assert page.count(RLO) == page.count(PDF)
        assert page.count("</title>") == page.count("</h1>") == 1
        # Title, heading, four rows of the model, two of the versions, code and message of the
        # warning, profile, source of the open surface, reason, key, and one
        # description for each of the five materials.
        assert page.count(ESCAPED) >= 19
        assert f"<code>{ESCAPED}</code>" in re.findall(
            r"Original file name</th><td>(.*?)</td>", page, flags=re.S
        )
        for name in names:
            assert html.escape(name) in page


def _values(page: str) -> list[tuple[str, str]]:
    """Every number of a screen page: the shown text and the exact SI value."""
    return [
        (html.unescape(shown), html.unescape(si))
        for si, shown in re.findall(r'<span data-si="([^"]*)"[^>]*>(.*?)</span>', page)
    ]


def test_the_print_variant_has_every_exact_si_value_in_the_text(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    screen, page = _page(*full), _page(*full, for_print=True)
    texts = [shown if shown == si else f"{shown} ({si})" for shown, si in _values(screen)]
    assert any("(" in text for text in texts)
    plain = html.unescape(re.sub(r"<[^>]*>", "\n", page))
    for text in set(texts):
        assert plain.count(text) >= texts.count(text), text
    assert "data-si" not in page
    assert "title=" not in page
    assert "tooltip" not in page
    assert f"<style>{_CSS}{_PRINT_CSS}</style>" in page
    assert _page(*full, for_print=False) == screen
    # No table is split into one that holds only names.
    assert not re.search(r"<thead><tr><th>[^<]*</th></tr></thead>", page)


def test_every_table_with_a_header_row_repeats_it_after_a_page_break(
    full: tuple[SolidificationInputs, SolidificationRun],
) -> None:
    for page in (_page(*full), _page(*full, for_print=True)):
        # A row with more than one <th> is a header row; a label is the only <th> of its row.
        headers = re.findall(r"(<thead>)?<tr>(?:<th[^>]*>[^<]*</th>){2,}</tr>", page)
        assert headers
        assert all(headers)


def test_the_report_package_does_not_load_the_solver() -> None:
    """Every command that writes a project report would pay for it (#2690)."""
    code = "import sys, mrfoundry.report; print('mrfoundry.solid' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
