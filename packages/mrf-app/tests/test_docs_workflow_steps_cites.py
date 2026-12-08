"""The ``file:line`` cites of ``docs/user/workflow-steps.md`` must point at the cited code.

The page "Where each row is in the code" cites code as ``path.py:N`` or ``path.py:N-M``.
Line numbers go stale when the code moves, so ``ANCHORS`` lists the doc's cites in order,
each with a text that the cited line must hold: the symbol, the ``tr()`` text or the
comment the page points at. A range ``N-M`` has two anchors, one for line ``N`` and one
for line ``M``, so a shifted range or a wrong end fails too. An anchor with a line break
starts on its line and goes on below it. The line numbers stay only in the doc. The test
fails when

- the doc's cites and ``ANCHORS`` differ in number, order or path (a cite was added,
  removed or moved: change ``ANCHORS`` the same way);
- the doc has a backticked ``file:N`` cite that the cite pattern does not read;
- a cited file does not exist, a range is reversed or a line is past the end of the file;
- a cited line no longer holds its anchor (fix the line number in the doc).

``app/`` in a cite is short for ``packages/mrf-app/src/mrfoundry/app/``, as the page says.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DOC = REPO / "docs/user/workflow-steps.md"
APP_PREFIX = "app/"
APP_DIR = "packages/mrf-app/src/mrfoundry/app/"

# A cite in backticks: a relative .py path, a colon and a line or a line range.
_CITE = re.compile(r"`((?:app|packages)/[\w/.-]+\.py):(\d+)(?:-(\d+))?`")

# Any backticked span that ends in ":N" or ":N-M": every one of them must be a _CITE.
_ANY_CITE = re.compile(r"`[^`\s]+:\d+(?:-\d+)?`")

# The doc's cites in order: (path as written in the doc, anchor of the first line, anchor
# of the last line of a range or None for a single line). The line numbers live only in
# the doc: they are what this test checks.
ANCHORS: list[tuple[str, str, str | None]] = [
    # 1. Import
    ("app/main_window.py", '"&New project from model..."', None),
    ("app/main_window.py", '"Open &model..."', None),
    ("app/main_window.py", '"STL unit"', None),
    ("app/model_panel.py", '"Size: {x}', '"Surface area: {area} cm²"'),
    ("app/model_panel.py", '"Volume: {volume} cm³"', None),
    ("app/model_panel.py", "TODO(source): show the mass", "no density source exists yet."),
    ("app/cli.py", 'commands.add_parser(\n        "import"', None),
    # 2. Orientation
    ("app/main_window.py", '"&Orientation"', '"Mold top: {direction}"'),
    ("app/main_window.py", "TODO(orientation-proposal)", "list its proposals in this menu"),
    ("app/cli.py", 'commands.add_parser(\n        "set-mold"', None),
    ("app/cli.py", '"--top"', None),
    # 3. Parting
    ("app/parting_plane_panel.py", '"Flat parting plane"', None),
    ("app/parting_plane_panel.py", '"&Mid-height"', None),
    ("app/parting_plane_panel.py", '"Undercuts are not checked yet."', None),
    ("app/cli.py", '"--parting-height"', None),
    # 4. Alloy and mold
    ("packages/mrf-project/src/mrfoundry/project/models.py", "alloy_id: str | None = Field(", None),
    ("packages/mrf-report/src/mrfoundry/report/html.py", '("Alloy", _e(project.alloy_id)', None),
    # 5. Modulus analysis
    ("app/main_window.py", '"&Analyze"', None),
    ("app/main_window.py", '"Find &hot spots"', None),
    ("app/analysis_resolution.py", '"Analysis resolution"', None),
    (
        "packages/mrf-workflow/src/mrfoundry/workflow/distance_analysis.py",
        "modulus = casting_modulus(",
        None,
    ),
    ("app/cli.py", 'commands.add_parser(\n        "analyze"', None),
    ("app/cli.py", 'commands.add_parser(\n        "run"', None),
    ("app/cli_hot_spots.py", "def add_hot_spots_parser(", None),
    ("app/cli_hot_spots.py", '"--convergence"', None),
    ("app/cli_hot_spots.py", '"--riser-zone"', None),
    ("app/cli_hot_spots.py", "Nothing is stored in the", "has no place for zones yet"),
    ("app/feeding_zone_panel.py", "not stored in the project", None),
    # 6. Risers
    (
        "app/feeding_zone_panel.py",
        "Feeding routes for the riser zones",
        "A riser is assumed at the hot spot",
    ),
    ("packages/mrf-rules/src/mrfoundry/rules/riser.py", "def size_cylindrical_riser(", None),
    ("packages/mrf-rules/src/mrfoundry/rules/riser.py", "def riser_feed_volume_check(", None),
    # 7. Gating system
    (
        "packages/mrf-rules/src/mrfoundry/rules/gating.py",
        '"""Gating system calculation',
        "solved for ``s`` (calibration",
    ),
    # 9. STEP
    ("app/main_window.py", '"Export S&TEP..."', None),
    ("app/main_window_step.py", "def export_step(", None),
    ("app/step_export.py", "fails the OCCT validity check", None),
    ("app/step_export.py", "differs from the solid when read back", None),
    ("app/cli.py", 'commands.add_parser(\n        "export-step"', None),
    # 10. Report
    ("app/main_window.py", '"&Export report..."', None),
    ("app/main_window_report.py", "def export_report(", None),
    ("app/report_pdf.py", '"""Draft: render the HTML report to PDF', None),
    ("app/cli.py", 'commands.add_parser(\n        "report"', None),
    (
        "packages/mrf-report/src/mrfoundry/report/html.py",
        "def _render(",
        'return "\\n".join(parts)',
    ),
    ("packages/mrf-report/src/mrfoundry/report/html.py", '"Mold top direction"', '"Parting plane"'),
]


def _doc_cites() -> list[tuple[str, str, int, int]]:
    """Every cite of the doc as (cite text, path, first line, last line)."""
    cites = []
    for match in _CITE.finditer(DOC.read_text(encoding="utf-8")):
        path, first, last = match.group(1), int(match.group(2)), match.group(3)
        cite = match.group(0).strip("`")
        cites.append((cite, path, first, int(last) if last else first))
    return cites


def _repo_path(path: str) -> Path:
    if path.startswith(APP_PREFIX):
        path = APP_DIR + path.removeprefix(APP_PREFIX)
    return REPO / path


def _line_text(path: str, line: int, extra: int) -> str:
    """Line ``line`` of the file plus ``extra`` lines below it."""
    lines = _repo_path(path).read_text(encoding="utf-8").splitlines()
    assert line <= len(lines), f"{path}:{line} is past the end of the file ({len(lines)} lines)"
    return "\n".join(lines[line - 1 : line + extra])


def _holds(path: str, line: int, anchor: str) -> bool:
    return anchor in _line_text(path, line, extra=anchor.count("\n"))


def test_the_doc_has_cites() -> None:
    assert len(_doc_cites()) >= 40, "the cite pattern no longer matches the doc"


def test_every_file_line_cite_is_read() -> None:
    text = DOC.read_text(encoding="utf-8")
    unread = sorted(set(_ANY_CITE.findall(text)) - set(m.group(0) for m in _CITE.finditer(text)))
    assert not unread, f"cites the test does not read (extend _CITE): {unread}"


def test_cites_and_anchors_match_in_order() -> None:
    in_doc = [(path, first != last) for _, path, first, last in _doc_cites()]
    expected = [(path, last is not None) for path, _, last in ANCHORS]
    assert in_doc == expected, (
        f"the cites of {DOC.name} and ANCHORS differ (path, or range vs single line): "
        "keep ANCHORS in the order of the doc"
    )


@pytest.mark.parametrize(
    ("cite", "path", "first", "last", "first_anchor", "last_anchor"),
    [(*cite, *anchors[1:]) for cite, anchors in zip(_doc_cites(), ANCHORS, strict=False)],
    ids=[cite[0] for cite in _doc_cites()[: len(ANCHORS)]],
)
def test_cite_points_at_its_anchors(
    cite: str, path: str, first: int, last: int, first_anchor: str, last_anchor: str | None
) -> None:
    assert _repo_path(path).is_file(), f"{cite}: the file does not exist"
    assert 1 <= first <= last, f"{cite}: the range is reversed or starts before line 1"
    hint = f"the code moved. Fix the line numbers in {DOC.name}."
    assert _holds(path, first, first_anchor), f"{cite}: line {first} lacks {first_anchor!r}: {hint}"
    if last_anchor is not None:
        assert _holds(path, last, last_anchor), f"{cite}: line {last} lacks {last_anchor!r}: {hint}"
