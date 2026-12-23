"""Self-contained HTML page of one gating calculation (ADR 0016).

The page is :func:`~mrfoundry.report.gating_section.render_gating_section` in a complete document
with the styles of the project report: inline CSS, no script and nothing loaded from the network.
A project does not store a gating calculation, so this page is not part of the project report.

No number is calculated here. Every text from the caller goes through
:func:`~mrfoundry.report.html.escape_bidi_closed`.
"""

from collections.abc import Iterable
from typing import Final

from mrfoundry.core.validity import Result
from mrfoundry.report.gating_section import render_gating_section
from mrfoundry.report.html import _DOCUMENT_END, _document_start, _notice_block, _table
from mrfoundry.report.html import escape_bidi_closed as _e
from mrfoundry.workflow.gating import GatingCalculation, GatingInputs

__all__ = ["render_gating_page"]

# The section says that it cannot show the direction, because the calculation does not record it.
_MOLD_TOP_NOTE: Final = (
    "the direction the levels were measured along, which the calculation itself does not record"
)


def render_gating_page(
    inputs: GatingInputs,
    result: Result[GatingCalculation],
    *,
    project_name: str,
    mold_top: str,
    gate_level_source: str,
    import_warnings: Iterable[str] = (),
) -> str:
    """Return the HTML document of a gating calculation made for a project.

    The same arguments give the same text.

    Args:
        inputs: The inputs the calculation was made with.
        result: What :func:`~mrfoundry.workflow.gating.calculate_gating` returned for ``inputs``.
        project_name: The name of the project whose casting model was used.
        mold_top: The mold top direction the levels are measured along, as text.
        gate_level_source: Where the reference gate level comes from, as text.
        import_warnings: The warnings of reading the casting model, which ``result`` does not have.

    Raises:
        ValueError: See :func:`~mrfoundry.report.gating_section.render_gating_section`.
        TypeError: As above.
    """
    parts = [
        _document_start(f"{_e(project_name)} - mrFOUNDRY gating calculation"),
        f"<h1>{_e(project_name)}</h1>",
        '<p class="note">mrFOUNDRY Cast Design - gating calculation. The calculation is not stored '
        "in the project: this page shows it as it was when the page was written, and a later "
        "change of the project or of the inputs does not change the page. The exact SI value of a "
        "converted or rounded number is in the <code>data-si</code> attribute and the tooltip of "
        "the value.</p>",
        "<h2>Project</h2>",
        _table(
            [
                ("Project name", _e(project_name)),
                ("Mold top of the project", f"{_e(mold_top)} ({_MOLD_TOP_NOTE})"),
                ("Reference gate level from", _e(gate_level_source)),
            ]
        ),
    ]
    if items := [f"<li>{_e(message)}</li>" for message in import_warnings]:
        parts.append(_notice_block("Warnings of reading the casting model", items))
    parts += [render_gating_section(inputs, result), _DOCUMENT_END]
    return "\n".join(parts)
