"""The HTML page of one gating calculation.

Every input is fictitious: round numbers that are not values of a real alloy, foundry or filter,
and source keys that name no real source. The section inside the page has its own tests
(``test_gating_section.py``).
"""

import dataclasses
import html
import re

import pytest

from mrfoundry.core.validity import Result
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.report.gating_page import render_gating_page
from mrfoundry.report.gating_section import render_gating_section
from mrfoundry.report.html import _BROWSER_PRINT_CSS, _CSS, _FOR_PRINT, _PRINT_CSS, _SCREEN_CSS
from mrfoundry.workflow.gating import (
    GatingCalculation,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    VelocityLimitInput,
    calculate_gating,
)

RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
PDF = "\u202c"  # POP DIRECTIONAL FORMATTING
HOSTILE = f'</title></h1><script>alert(1)</script><img src="http://x.invalid/a">&\'{RLO}'

INPUTS = GatingInputs(
    gate_level_m=0.0,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
    gating_mass_kg=5.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5, source_keys=("FakeMu2000",), effective_head_method="fill_profile"
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="sand",
    pour_time=ManualPourTime(pour_time_s=4.0),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.0, 0.05, 0.0)),),
)
"""Fictitious inputs."""

IDENTITY = {
    "model_path": "input/fictitious.stl",
    "model_sha256": "0123456789abcdef" * 4,
    "model_length_unit": "mm",
    "build_commit": "89abcdef01" * 4,
    "app_version": "1.2.3",
}
"""A fictitious model file and program, without the scale, which is a number."""


@pytest.fixture(scope="module")
def result() -> Result[GatingCalculation]:
    mesh = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    box = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    return calculate_gating(box, (0.0, 0.0, 1.0), INPUTS, layer_count=50)


def _page(result: Result[GatingCalculation], text: str = "Fictitious", **kwargs: object) -> str:
    identity = {name: str(kwargs.get(name, value)) for name, value in IDENTITY.items()}
    warnings = kwargs.get("import_warnings", ())
    assert isinstance(warnings, tuple)
    scale_to_m = kwargs.get("model_scale_to_m", 0.001)
    assert isinstance(scale_to_m, float)
    for_print = kwargs.get("for_print", False)
    assert isinstance(for_print, bool)
    unit_assumed = kwargs.get("model_unit_assumed", False)
    assert isinstance(unit_assumed, bool)
    return render_gating_page(
        INPUTS,
        result,
        project_name=text,
        mold_top=text,
        gate_level_source=text,
        **identity,
        model_scale_to_m=scale_to_m,
        model_unit_assumed=unit_assumed,
        import_warnings=warnings,
        for_print=for_print,
    )


def test_the_page_is_a_complete_document_with_the_section_and_the_report_styles(
    result: Result[GatingCalculation],
) -> None:
    page = _page(result)
    assert page.startswith('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">\n')
    assert page.endswith("</body></html>\n")
    assert "<title>Fictitious - mrFOUNDRY gating calculation</title>" in page
    assert "<h1>Fictitious</h1>" in page
    assert f"<style>{_CSS}{_SCREEN_CSS}{_BROWSER_PRINT_CSS}</style>" in page
    assert page.count(render_gating_section(INPUTS, result, mold_top_shown=True)) == 1
    assert "not validated against measured pours" in page
    assert "The calculation is not stored in the project" in page
    assert page == _page(result)


@pytest.mark.parametrize("for_print", [False, True])
def test_the_page_names_the_model_file_and_the_program_in_the_words_of_the_report(
    result: Result[GatingCalculation], for_print: bool
) -> None:
    page = _page(result, for_print=for_print)
    for label, value in (
        ("Model file", "<code>input/fictitious.stl</code>"),
        ("Model file SHA-256", f"<code>{'0123456789abcdef' * 4}</code>"),
        ("Build commit", f"<code>{'89abcdef01' * 4}</code>"),
        ("App version (mrf-app)", "1.2.3"),
    ):
        row = rf"<tr><th[^>]*>{re.escape(label)}</th><td>{re.escape(value)}</td></tr>"
        assert len(re.findall(row, page)) == 1, label


@pytest.mark.parametrize("for_print", [False, True])
def test_the_page_names_the_mold_top_and_does_not_say_that_it_is_not_shown(
    result: Result[GatingCalculation], for_print: bool
) -> None:
    page = _page(result, "+z", for_print=for_print)
    assert "Mold top of the project</th><td>+z (" in page
    assert "Levels are heights along the mold-top direction in model coordinates" in page
    assert "not shown here" not in page
    assert "not shown here" in render_gating_section(INPUTS, result)


def test_two_models_with_the_same_file_name_give_different_pages(
    result: Result[GatingCalculation],
) -> None:
    assert _page(result) != _page(result, model_sha256="f" * 64)


@pytest.mark.parametrize(
    ("unit", "scale_to_m", "shown", "exact"),
    [
        ("mm", 0.001, "0.001 m", "0.001 m"),
        ("cm", 0.01, "0.01 m", "0.01 m"),
        ("in", 0.0254, "0.0254 m", "0.0254 m"),
        ("0.3 m", 0.1 * 3, "0.3 m", "0.30000000000000004 m"),  # a STEP file can declare any unit
    ],
)
def test_the_page_gives_the_length_unit_in_the_words_of_the_report(
    result: Result[GatingCalculation], unit: str, scale_to_m: float, shown: str, exact: str
) -> None:
    """The words of the row "Input length unit" of an analysis in the project report."""
    span = f'<span data-si="{exact}" title="{exact}">{shown}</span>'
    text = shown if shown == exact else f"{shown} ({exact})"
    for for_print, scale in ((False, span), (True, text)):
        page = _page(
            result, model_length_unit=unit, model_scale_to_m=scale_to_m, for_print=for_print
        )
        (cell,) = re.findall(r"<th[^>]*>Input length unit</th><td>(.*?)</td>", page)
        assert cell == f"{unit} (scale to meters {scale} per original unit)"


@pytest.mark.parametrize("for_print", [False, True])
def test_the_page_says_that_the_length_unit_was_assumed(
    result: Result[GatingCalculation], for_print: bool
) -> None:
    given = _page(result, for_print=for_print)
    assumed = _page(result, for_print=for_print, model_unit_assumed=True)
    assert "assumed (scale" not in given
    assert assumed.count("<td>mm, assumed (scale to meters ") == 1
    assert assumed.replace("<td>mm, assumed (scale", "<td>mm (scale") == given


def test_the_page_loads_nothing(result: Result[GatingCalculation]) -> None:
    page = _page(result)
    assert not re.search(r"<(script|link|img|iframe|object|embed|base)\b", page)
    assert not re.search(r"\b(src|href)\s*=|url\(|@import|https?:", page)


def test_the_import_warnings_are_shown_only_when_there_are_some(
    result: Result[GatingCalculation],
) -> None:
    title = "Warnings of reading the casting model"
    assert title not in _page(result)
    page = _page(result, import_warnings=("fictitious <first>", "fictitious second"))
    assert f"<h3>{title} (2)</h3>" in page
    assert "<li>fictitious &lt;first&gt;</li><li>fictitious second</li>" in page


@pytest.mark.parametrize("for_print", [False, True])
def test_no_warnings_of_the_calculation_does_not_contradict_an_import_warning(
    result: Result[GatingCalculation], for_print: bool
) -> None:
    assert not result.warnings
    page = _page(result, import_warnings=("fictitious",), for_print=for_print)
    assert "Warnings of reading the casting model (1)" in page
    assert page.count('<p class="ok">No warnings of the calculation.</p>') == 1
    assert "No warnings." not in page
    without = _page(result, for_print=for_print)
    assert without.count('<p class="ok">No warnings.</p>') == 1
    assert "No warnings of the calculation" not in without


def test_hostile_text_is_escaped(result: Result[GatingCalculation]) -> None:
    identity = dict.fromkeys(IDENTITY, HOSTILE)
    page = _page(result, HOSTILE, import_warnings=(HOSTILE,), **identity)
    assert not re.search(r"<(script|img)", page)
    # Title, heading, six rows of the project table, the warning and two rows of the versions.
    assert page.count(html.escape(HOSTILE) + PDF) == 11
    assert page.count(RLO) == page.count(PDF)
    assert page.count("</title>") == page.count("</h1>") == 1


def _values(page: str) -> list[tuple[str, str]]:
    """Every number of a screen page: the shown text and the exact SI value."""
    return [
        (html.unescape(shown), html.unescape(si))
        for si, shown in re.findall(r'<span data-si="([^"]*)"[^>]*>(.*?)</span>', page)
    ]


def test_the_print_variant_has_every_exact_si_value_in_the_text(
    result: Result[GatingCalculation],
) -> None:
    screen, page = _page(result), _page(result, for_print=True)
    values = _values(screen)
    changed = [(shown, si) for shown, si in values if shown != si]
    assert changed
    assert len(changed) < len(values)
    texts = [shown if shown == si else f"{shown} ({si})" for shown, si in values]
    # The wide tables are split there, which moves cells, so count the texts.
    plain = html.unescape(re.sub(r"<[^>]*>", "\n", page))
    for text in set(texts):
        assert plain.count(text) >= texts.count(text), text
    assert "data-si" not in page
    assert "title=" not in page
    assert "tooltip" not in page
    assert "is printed in parentheses after it. The numbers in the warnings can be rounded" in page
    assert f"<style>{_CSS}{_PRINT_CSS}</style>" in page
    assert page == _page(result, for_print=True)


def test_the_screen_variant_is_the_default_and_does_not_change(
    result: Result[GatingCalculation],
) -> None:
    before = _page(result)
    _page(result, for_print=True)
    assert _page(result) == _page(result, for_print=False) == before
    assert "attribute and the tooltip of the value" in before
    assert "printed in parentheses" not in before


def test_the_print_flag_is_reset_after_an_error(result: Result[GatingCalculation]) -> None:
    other = dataclasses.replace(INPUTS, gating_mass_kg=6.0)
    with pytest.raises(ValueError, match="gating_mass_kg differs"):
        render_gating_page(
            other,
            result,
            project_name="",
            mold_top="",
            gate_level_source="",
            **IDENTITY,
            model_scale_to_m=0.001,
            model_unit_assumed=False,
            for_print=True,
        )
    assert not _FOR_PRINT.get()


def _ingate_tables(page: str) -> list[list[list[str]]]:
    """The rows of cells of every table with one row per ingate."""
    tables = [
        [re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row) for row in re.findall(r"<tr>.*?</tr>", body)]
        for body in re.findall(r"<table[^>]*>(.*?)</table>", page, re.S)
    ]
    return [table for table in tables if table and table[0][0] == "Ingate"]


def test_the_ingate_tables_are_split_for_print_without_losing_a_column(
    result: Result[GatingCalculation],
) -> None:
    """Side by side, the columns with the exact values are so narrow that numbers break."""
    positions, velocities = _ingate_tables(_page(result))
    split = _ingate_tables(_page(result, for_print=True))
    assert len(split) == 4
    for whole, first, second in ((positions, *split[:2]), (velocities, *split[2:])):
        assert first[0] + second[0][1:] == whole[0]
        assert len(first) == len(second) == len(whole)
        assert [row[0] for row in first] == [row[0] for row in second]
        assert max(len(row) for row in first + second) <= 4
    # One coordinate per line.
    assert split[0][1][1] == "0 mm (0.0 m),<br>50 mm (0.05 m),<br>0 mm (0.0 m)"


def test_several_values_of_a_cell_are_on_separate_lines_only_for_print() -> None:
    inputs = dataclasses.replace(
        INPUTS,
        riser_volumes_m3=(0.0001, 0.0002),
        ingates=(IngateInput((0.0, 0.05, 0.0), 0.0004), IngateInput((0.2, 0.05, 0.0), 0.0008)),
    )
    mesh = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    box = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    result = calculate_gating(box, (0.0, 0.0, 1.0), inputs, layer_count=50)
    screen, page = (
        render_gating_page(
            inputs,
            result,
            project_name="",
            mold_top="",
            gate_level_source="",
            **IDENTITY,
            model_scale_to_m=0.001,
            model_unit_assumed=False,
            for_print=for_print,
        )
        for for_print in (False, True)
    )
    for cell in (
        "100 cm3 (0.0001 m3),<br>200 cm3",
        "4 cm2 (0.0004 m2),<br>8 cm2",
        "0.8 kg,<br>1.6 kg",
    ):
        assert cell in page, cell
    assert ",<br>" not in screen
    # The header rows are repeated after a page break, of the PDF and of a browser's print.
    assert page.count("<thead><tr><th>") == 5  # the inputs and the four ingate tables
    assert screen.count("<thead><tr><th>") == 3  # the inputs and the two ingate tables
