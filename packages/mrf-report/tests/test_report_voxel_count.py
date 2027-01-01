"""The "Thinnest wall" row never shows a voxel count flagged as too few as the minimum (#1819).

The count was rounded to three significant digits, so 3.996 voxels read "4 voxels across" below
a warning that says there are fewer than 4.
"""

import re
from datetime import UTC, datetime

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    LoadedProject,
    Project,
    Provenance,
)
from mrfoundry.report import render_html

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
WALL_QUANTITY = "voxels_across_thinnest_wall"


def _wall_row(
    voxels: float, *, quantity: str | None, minimum: float = 4.0, for_print: bool = False
) -> str:
    """The value cell of the "Thinnest wall" row; ``quantity`` is that of the one warning."""
    warnings = (
        []
        if quantity is None
        else [
            AnalysisWarning(
                code="out_of_range",
                message="m",
                quantity=quantity,
                value=voxels,
                valid_min=minimum,
                unit="1",
            )
        ]
    )
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.01, 0.01, 0.01),
        max_distance_m=0.02,
        thinnest_wall_m=0.03996,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=voxels,
        min_voxels_across_wall=minimum,
        warnings=warnings,
    )
    project = Project(name="Bracket", created_at=NOW, modified_at=NOW, analyses=[record])
    loaded = LoadedProject(project=project, provenance=Provenance(), files={})
    report = render_html(loaded, project_sha256="0" * 64, for_print=for_print)
    match = re.search(r"<th[^>]*>Thinnest wall</th><td>(.*?)</td>", report)
    assert match, "no thinnest wall row"
    return match[1]


@pytest.mark.parametrize(
    ("voxels", "minimum", "shown"),
    [
        (3.996, 4.0, "3.996"),
        (3.99996, 4.0, "3.99996"),
        (3.9999999999999996, 4.0, "3.9999999999999996"),  # one ulp below the minimum
        (9.996, 10.0, "9.996"),
        (999.92, 1000.0, "999.92"),  # two decimals, as in the mrf command, not "999.9"
        (999.6, 1000.0, "999.60"),
        (999.996, 1000.0, "999.996"),
        (0.003996, 0.004, "0.003996"),  # two or three decimals would read as zero or the minimum
        (3.994, 4.0, "3.99"),  # three digits already read below the minimum
        (1.3333333333333333, 4.0, "1.33"),
    ],
)
def test_a_flagged_count_reads_below_the_minimum(voxels: float, minimum: float, shown: str) -> None:
    row = _wall_row(voxels, quantity=WALL_QUANTITY, minimum=minimum)
    assert f'<span data-si="{voxels!r}" title="{voxels!r}">{shown}</span> voxels across)' in row


@pytest.mark.parametrize("quantity", [None, "voxel_volume_deviation"])
@pytest.mark.parametrize(
    ("voxels", "shown"), [(6.333333333333333, "6.33"), (3.9999999, "4"), (4.0, "4")]
)
def test_a_count_that_passed_the_check_keeps_three_digits(
    voxels: float, shown: str, quantity: str | None
) -> None:
    row = _wall_row(voxels, quantity=quantity)
    assert f'<span data-si="{voxels!r}" title="{voxels!r}">{shown}</span> voxels across)' in row


@pytest.mark.parametrize(
    ("voxels", "quantity", "shown"),
    [
        (3.996, WALL_QUANTITY, "3.996"),  # exact as shown: no parentheses
        (3.99612345, WALL_QUANTITY, "3.996 (3.99612345)"),
        (3.9999999, None, "4 (3.9999999)"),
    ],
)
def test_the_print_variant_keeps_the_exact_count(
    voxels: float, quantity: str | None, shown: str
) -> None:
    row = _wall_row(voxels, quantity=quantity, for_print=True)
    assert f", {shown} voxels across)" in row


@pytest.mark.parametrize(
    ("voxels", "shown"),
    [
        (999.92, "999.92"),
        (999.6, "999.60 (999.6)"),  # the text of the mrf command, then the exact value
    ],
)
def test_the_print_variant_near_a_large_minimum(voxels: float, shown: str) -> None:
    row = _wall_row(voxels, quantity=WALL_QUANTITY, minimum=1000.0, for_print=True)
    assert f", {shown} voxels across)" in row


def test_the_warning_quantity_is_that_of_the_mesh_package() -> None:
    from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
    from mrfoundry.report.html import _VOXELS_ACROSS_WALL_QUANTITY

    assert _VOXELS_ACROSS_WALL_QUANTITY == VOXELS_ACROSS_WALL_QUANTITY == WALL_QUANTITY


def test_a_flagged_count_above_the_minimum_keeps_three_digits() -> None:
    # The check never stores such a record; more digits could not bring it below the minimum.
    row = _wall_row(4.001, quantity=WALL_QUANTITY)
    assert '<span data-si="4.001" title="4.001">4</span> voxels across)' in row
