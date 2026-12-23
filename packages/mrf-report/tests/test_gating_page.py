"""The HTML page of one gating calculation.

Every input is fictitious: round numbers that are not values of a real alloy, foundry or filter,
and source keys that name no real source. The section inside the page has its own tests
(``test_gating_section.py``).
"""

import html
import re

import pytest

from mrfoundry.core.validity import Result
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.report.gating_page import render_gating_page
from mrfoundry.report.gating_section import render_gating_section
from mrfoundry.report.html import _BROWSER_PRINT_CSS, _CSS, _SCREEN_CSS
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


@pytest.fixture(scope="module")
def result() -> Result[GatingCalculation]:
    mesh = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    box = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    return calculate_gating(box, (0.0, 0.0, 1.0), INPUTS, layer_count=50)


def _page(result: Result[GatingCalculation], text: str = "Fictitious", **kwargs: object) -> str:
    warnings = kwargs.get("import_warnings", ())
    assert isinstance(warnings, tuple)
    return render_gating_page(
        INPUTS,
        result,
        project_name=text,
        mold_top=text,
        gate_level_source=text,
        import_warnings=warnings,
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
    assert page.count(render_gating_section(INPUTS, result)) == 1
    assert "not validated against measured pours" in page
    assert "The calculation is not stored in the project" in page
    assert page == _page(result)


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


def test_hostile_text_is_escaped(result: Result[GatingCalculation]) -> None:
    page = _page(result, HOSTILE, import_warnings=(HOSTILE,))
    assert not re.search(r"<(script|img)", page)
    # Title, heading, three rows of the project table and the warning.
    assert page.count(html.escape(HOSTILE) + PDF) == 6
    assert page.count(RLO) == page.count(PDF)
    assert page.count("</title>") == page.count("</h1>") == 1
