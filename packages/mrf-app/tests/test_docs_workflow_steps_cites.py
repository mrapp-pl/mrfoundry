"""The ``file:line`` cites of ``docs/user/workflow-steps.md`` must point at the cited code.

The page "Where each row is in the code" cites code as ``path.py:N`` or ``path.py:N-M``.
Line numbers go stale when the code moves, so ``ANCHORS`` lists the doc's cites in order,
each with a text that the cited line (or one line of the cited range) must hold: the
symbol, the ``tr()`` text or the comment the page points at. The line numbers stay only
in the doc. The test fails when

- the doc's cites and ``ANCHORS`` differ in number, order or path (a cite was added,
  removed or moved: change ``ANCHORS`` the same way);
- a cited file does not exist or the line is past its end;
- the cited line or range no longer holds its anchor (fix the line number in the doc).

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

# The doc's cites in order: (path as written in the doc, text the cited lines must hold).
# Only the line numbers are left out: they live in the doc and are what this test checks.
ANCHORS: list[tuple[str, str]] = [
    # 1. Import
    ("app/main_window.py", '"&New project from model..."'),
    ("app/main_window.py", '"Open &model..."'),
    ("app/main_window.py", '"STL unit"'),
    ("app/model_panel.py", '"Watertight: yes"'),
    ("app/model_panel.py", '"Volume: {volume} cm³"'),
    ("app/model_panel.py", "TODO(source): show the mass"),
    ("app/cli.py", 'commands.add_parser(\n        "import"'),
    # 2. Orientation
    ("app/main_window.py", '"Mold top: {direction}"'),
    ("app/main_window.py", "TODO(orientation-proposal)"),
    ("app/cli.py", 'commands.add_parser(\n        "set-mold"'),
    ("app/cli.py", '"--top"'),
    # 3. Parting
    ("app/parting_plane_panel.py", '"Flat parting plane"'),
    ("app/parting_plane_panel.py", '"&Mid-height"'),
    ("app/parting_plane_panel.py", '"Undercuts are not checked yet."'),
    ("app/cli.py", '"--parting-height"'),
    # 4. Alloy and mold
    ("packages/mrf-project/src/mrfoundry/project/models.py", "alloy_id:"),
    ("packages/mrf-report/src/mrfoundry/report/html.py", '("Alloy",'),
    # 5. Modulus analysis
    ("app/main_window.py", '"&Analyze"'),
    ("app/main_window.py", '"Find &hot spots"'),
    ("app/analysis_resolution.py", '"Analysis resolution"'),
    ("packages/mrf-workflow/src/mrfoundry/workflow/distance_analysis.py", "casting_modulus("),
    ("app/cli.py", 'commands.add_parser(\n        "analyze"'),
    ("app/cli.py", 'commands.add_parser(\n        "run"'),
    ("app/cli_hot_spots.py", "def add_hot_spots_parser("),
    ("app/cli_hot_spots.py", '"--convergence"'),
    ("app/cli_hot_spots.py", '"--riser-zone"'),
    ("app/cli_hot_spots.py", "Nothing is stored in the"),
    ("app/feeding_zone_panel.py", "not stored in the project"),
    # 6. Risers
    ("app/feeding_zone_panel.py", "A riser is assumed at the hot spot of its zone"),
    ("packages/mrf-rules/src/mrfoundry/rules/riser.py", "def size_cylindrical_riser("),
    ("packages/mrf-rules/src/mrfoundry/rules/riser.py", "def riser_feed_volume_check("),
    # 7. Gating system
    ("packages/mrf-rules/src/mrfoundry/rules/gating.py", "``G9``"),
    # 9. STEP
    ("app/main_window.py", '"Export S&TEP..."'),
    ("app/main_window_step.py", "def export_step("),
    ("app/step_export.py", "fails the OCCT validity check"),
    ("app/step_export.py", "differs from the solid when read back"),
    ("app/cli.py", 'commands.add_parser(\n        "export-step"'),
    # 10. Report
    ("app/main_window.py", '"&Export report..."'),
    ("app/main_window_report.py", "def export_report("),
    ("app/report_pdf.py", '"""Draft: render the HTML report to PDF'),
    ("app/cli.py", 'commands.add_parser(\n        "report"'),
    ("packages/mrf-report/src/mrfoundry/report/html.py", "_versions_section(loaded)"),
    ("packages/mrf-report/src/mrfoundry/report/html.py", '"Mold top direction"'),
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


def _cited_text(path: str, first: int, last: int, extra: int) -> str:
    """The cited lines plus ``extra`` lines after them (for an anchor over a line break)."""
    lines = _repo_path(path).read_text(encoding="utf-8").splitlines()
    assert 1 <= first <= last <= len(lines), f"{path}:{first}-{last} is past the end of the file"
    return "\n".join(lines[first - 1 : last + extra])


def test_the_doc_has_cites() -> None:
    assert len(_doc_cites()) >= 40, "the cite pattern no longer matches the doc"


def test_cites_and_anchors_match_in_order() -> None:
    in_doc = [path for _, path, _, _ in _doc_cites()]
    assert in_doc == [path for path, _ in ANCHORS], (
        f"the cites of {DOC.name} and ANCHORS differ: keep ANCHORS in the order of the doc"
    )


@pytest.mark.parametrize(
    ("cite", "path", "first", "last", "anchor"),
    [(*cite, anchor) for cite, (_, anchor) in zip(_doc_cites(), ANCHORS, strict=False)],
    ids=[cite[0] for cite in _doc_cites()[: len(ANCHORS)]],
)
def test_cite_points_at_its_anchor(
    cite: str, path: str, first: int, last: int, anchor: str
) -> None:
    assert _repo_path(path).is_file(), f"{cite}: the file does not exist"
    # An anchor over a line break starts on the cited line and may end after it.
    text = _cited_text(path, first, last, extra=anchor.count("\n"))
    assert anchor in text, (
        f"{cite} no longer holds {anchor!r}: the code moved. Fix the line number in {DOC.name}."
    )
