"""The HTML page that lists the risers and the parts of a gating system.

Every size is a round test value, not one of a real casting.
"""

import dataclasses
import html
import math
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec
from mrfoundry.report.html import _BROWSER_PRINT_CSS, _CSS, _FOR_PRINT, _PRINT_CSS, _SCREEN_CSS
from mrfoundry.report.parts_page import ListedPart, ListedRiser, PartVolume, render_parts_page

RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
HOSTILE = f'</title></h1><script>alert(1)</script><img src="http://x.invalid/a">&\'{RLO}'
_UP = (0.0, 0.0, 1.0)

RISER = ListedRiser(
    RiserSpec(
        id="riser_1",
        kind="blind",
        dimensions=RiserDimensions(
            body_d_m=0.04, body_h_m=0.1, neck=RiserNeck(d_m=0.0225, h_m=0.0075)
        ),
        placement=RiserPlacement(base_m=(0.05, -0.025, 0.1005), axis=_UP),
    ),
    PartVolume(0.000125),
)
OPEN_RISER = ListedRiser(
    RiserSpec(
        id="top",
        kind="open",
        dimensions=RiserDimensions(body_d_m=0.06, body_h_m=0.09, neck=None),
        placement=RiserPlacement(base_m=(0.0, 0.0, 0.0), axis=(1.0, 0.0, 1.0)),
    ),
    PartVolume(0.00025),
)
PART = ListedPart(
    name="Ingate 1",
    lengths_m=[("Width of the base", 0.03), ("Height", 0.008)],
    angles_rad=[("Draft of each side", math.radians(5.0))],
    points_m=[("Point on the casting", (0.06, 1e-17, -0.0125))],
    directions=[("Direction of the height", _UP)],
    volume=PartVolume(0.00004),
    note="A note about the points.",
)
ARGUMENTS: dict[str, Any] = {
    "project_name": "Fictitious",
    "model_path": "input/fictitious.stl",
    "model_sha256": "0123456789abcdef" * 4,
    "model_length_unit": "mm",
    "model_scale_to_m": 0.001,
    "model_unit_assumed": False,
    "mold_top": "+z",
    "listed_at": datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC),
    "build_commit": "89abcdef01" * 4,
    "app_version": "1.2.3",
}


def _page(
    risers: tuple[ListedRiser, ...] = (RISER,),
    parts: tuple[ListedPart, ...] = (PART,),
    **changes: Any,
) -> str:
    return render_parts_page(risers, parts, **(ARGUMENTS | changes))


def _text(page: str) -> str:
    """What the reader sees, in one line, with a bar at every cell, line and paragraph."""
    body = page.partition("</head>")[2]
    text = re.sub(r"</(?:t[dhr]|p|h\d)>|<br>", " | ", body)
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", text)).split())


def test_the_page_is_a_complete_document_in_the_style_of_the_report() -> None:
    page = _page()
    assert page.startswith('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">\n')
    assert page.endswith("</body></html>\n")
    assert "<title>Fictitious - mrFOUNDRY parts list</title>" in page
    assert f"<style>{_CSS}{_SCREEN_CSS}{_BROWSER_PRINT_CSS}</style>" in page
    assert page == _page()


def test_a_riser_has_its_sizes_its_place_and_its_volume() -> None:
    text = _text(_page(risers=(RISER, OPEN_RISER)))
    assert (
        "| 1 | riser_1 | blind | diameter 40 | height 100 | diameter 22.5 | height 7.5 | "
        "x 50 | y -25 | z 100.5 | x 0 | y 0 | z 1 | 125 |" in text
    )
    assert (
        "| 2 | top | open | diameter 60 | height 90 | no neck | x 0 | y 0 | z 0 | "
        "x 0.707107 | y 0 | z 0.707107 | 250 |" in text
    )
    assert "Body (mm) | Neck (mm) | Base point (mm) | Axis | Volume (cm3)" in text
    assert "The base point is the center of the end of the neck at the casting" in text
    assert "Sleeve" not in text


def test_a_sleeve_is_named() -> None:
    spec = RISER.spec.model_copy(update={"sleeve_id": "sleeve_a"})
    text = _text(_page(risers=(dataclasses.replace(RISER, spec=spec), OPEN_RISER)))
    assert "Volume (cm3) | Sleeve ID |" in text
    assert "| 125 | sleeve_a |" in text
    assert "| 250 | none |" in text


def test_a_gating_part_has_its_own_sizes_and_points() -> None:
    text = _text(_page())
    assert (
        "| Ingate 1 | Width of the base: 30 mm | Height: 8 mm | Draft of each side: 5 degrees | "
        "Point on the casting: 60, 0, -12.5 mm | Direction of the height: 0, 0, 1 | 40 |"
    ) in text


def test_a_note_stands_once_for_the_parts_that_share_it() -> None:
    other = dataclasses.replace(PART, name="Ingate 2")
    page = _page(parts=(PART, other))
    assert page.count("<ul><li>A note about the points.</li></ul><table>") == 1
    assert "<ul>" not in _page(parts=(dataclasses.replace(PART, note=""),))


def test_the_head_says_what_the_numbers_refer_to() -> None:
    text = _text(_page())
    for said in (
        "| Project name | Fictitious |",
        "| Model file of the casting | input/fictitious.stl |",
        f"| Model file SHA-256 | {'0123456789abcdef' * 4} |",
        "| Input length unit | mm (scale to meters 0.001 m per original unit) |",
        "| Unit of all sizes | mm; volumes are in cm3 and angles in degrees |",
        "| Positions | x, y and z in mm from the origin of the casting model, along the axes of "
        "that model |",
        "| Up in the mold (mold top) | +z of the casting model |",
        "| Lists as of | 2027-01-02 03:04:05 UTC |",
        "| App version (mrf-app) | 1.2.3 |",
        "They have no allowance for shrinkage and none for machining, and no draft except",
        "There is no sum, because parts can overlap each other or reach into the casting",
        "not stored in the project: this page shows what the window of the program held",
    ):
        assert said in text, said
    assert text.index("no allowance for shrinkage") < text.index("Project name")


def test_an_unknown_mold_top_and_an_assumed_unit_are_said() -> None:
    text = _text(_page(mold_top=None, model_unit_assumed=True))
    assert "| Up in the mold (mold top) | not set in the project |" in text
    assert "| Input length unit | mm, assumed (" in text


def test_the_time_is_given_in_utc() -> None:
    there = datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=5)))
    assert "| Lists as of | 2027-01-01 22:04:05 UTC |" in _text(_page(listed_at=there))
    with pytest.raises(ValueError, match="time zone"):
        _page(listed_at=datetime(2027, 1, 2))


def test_an_empty_list_is_said_and_two_are_refused() -> None:
    risers_only, parts_only = _text(_page(parts=())), _text(_page(risers=()))
    assert "The list of the parts of the gating system was empty." in risers_only
    assert "riser_1" in risers_only
    assert "The list of risers was empty." in parts_only
    assert "Ingate 1" in parts_only
    with pytest.raises(ValueError, match="neither a riser nor a part"):
        _page(risers=(), parts=())


def test_a_part_without_a_volume_has_the_reason() -> None:
    part = dataclasses.replace(PART, volume=PartVolume(None, "the solid <failed>"))
    page = _page(parts=(part,))
    assert "<td>no volume: the solid &lt;failed&gt;</td>" in page


@pytest.mark.parametrize(
    ("volume_m3", "reason"),
    [(None, ""), (1.0, "why"), (0.0, ""), (-1.0, ""), (math.inf, ""), (math.nan, "")],
)
def test_a_volume_is_a_number_or_a_reason(volume_m3: float | None, reason: str) -> None:
    with pytest.raises(ValueError, match="reason"):
        PartVolume(volume_m3, reason)


def test_the_exact_value_is_in_the_tooltip_on_a_screen_only() -> None:
    length_m = 0.123456789
    part = dataclasses.replace(PART, lengths_m=[("Height", length_m)])
    page = _page(parts=(part,))
    assert f'<span data-si="{length_m!r} m" title="{length_m!r} m">123.457</span> mm' in page
    assert "the exact SI value is in the" in page
    printed = _page(parts=(part,), for_print=True)
    assert "Height: 123.457 mm<br>" in printed
    assert "data-si" not in printed
    assert "rounded to six significant digits" in printed
    assert _PRINT_CSS in printed
    assert not _FOR_PRINT.get()


@pytest.mark.parametrize("for_print", [False, True])
def test_texts_are_escaped(for_print: bool) -> None:
    part = ListedPart(
        name=HOSTILE,
        lengths_m=[(HOSTILE, 0.01)],
        angles_rad=[(HOSTILE, 0.1)],
        points_m=[(HOSTILE, _UP)],
        directions=[(HOSTILE, _UP)],
        volume=PartVolume(None, HOSTILE),
        note=HOSTILE,
    )
    texts = ("project_name", "model_path", "model_sha256", "model_length_unit", "mold_top")
    changes: dict[str, Any] = dict.fromkeys((*texts, "build_commit", "app_version"), HOSTILE)
    page = _page(parts=(part,), for_print=for_print, **changes)
    assert "<script" not in page
    assert "<img" not in page
    assert page.count("</title>") == page.count("</h1>") == 1
    assert page.count(RLO) == page.count("\u202c") == 16  # the project name is there three times
