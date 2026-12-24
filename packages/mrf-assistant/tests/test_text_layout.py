"""Tests for mrfoundry.assistant.text_layout and mrfoundry.assistant.text_tables."""

import pytest

from mrfoundry.assistant.text_layout import TextLayout
from mrfoundry.assistant.text_tables import TextTables


def governors(text: str, words: str) -> list[str]:
    return [text[a:b].strip() for a, b in TextLayout(text).governors(text.index(words))]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("## Riser\n\nHeight: 5 cm", ["## Riser"]),
        ("## Riser\n### Limits\nHeight: 5 cm", ["## Riser", "### Limits"]),
        ("## Riser\n### Limits\n## Neck\nHeight: 5 cm", ["## Neck"]),
        ("Limits\n\n- Height: 5 cm", ["Limits"]),
        ("## Riser\n\nLimits\n\nHeight: 5 cm", ["## Riser", "Limits"]),
        ("This is a sentence.\n\nHeight: 5 cm", []),
        ("Raise it by:\n- Height: 5 cm", ["Raise it by:"]),
        ("Raise it by:\n\n- Width\n\n- Height: 5 cm", ["Raise it by:"]),
        ("Raise it by:\n\nHeight: 5 cm", ["Raise it by:"]),
        ("Raise it by:\n- Width\n\nHeight: 5 cm", []),
        ("Raise it by:\n- Width\n\nSizes:\n- Height: 5 cm", ["Sizes:"]),
        ("- Riser\n  - Neck\n    - Width\n  - Height: 5 cm", ["- Riser"]),
        ("- Riser\n\n  - Neck\n    - Height: 5 cm", ["- Riser", "- Neck"]),
        ("- Riser\n- Height: 5 cm", []),
        ("## Riser\n- Zone\n  - Height: 5 cm", ["## Riser", "- Zone"]),
        ("Height: 5 cm", []),
    ],
)
def test_the_lines_that_govern_a_line(text: str, expected: list[str]) -> None:
    assert governors(text, "Height") == expected


TABLE = """\
| Name | Kind | Value | Note |
|---|---|---|---|
| Riser | required | 5 cm | old |
| Limits | | | |
| Neck | | 6 cm | new |
| Core | | 7 cm | |

8 cm"""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("5 cm", ["required", "old"]),
        ("6 cm", ["", "new", "Limits", ""]),
        ("7 cm", ["", "", "Limits", ""]),
        ("8 cm", None),
    ],
)
def test_the_other_cells_that_describe_a_value(value: str, expected: list[str] | None) -> None:
    places = [TABLE.index(text) for text in ("5 cm", "6 cm", "7 cm", "8 cm")]
    titles = TextTables(TABLE).titles(places).get(TABLE.index(value))
    assert (titles and [TABLE[a:b].strip() for a, b in titles]) == expected
