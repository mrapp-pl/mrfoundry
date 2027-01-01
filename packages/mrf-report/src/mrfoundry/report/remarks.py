"""The "Remarks" section of the HTML report: the caster's free-text remarks.

The remarks are stored in ``project.json`` (``Project.remarks``). The report shows them as
stored, oldest first, with the time each was written (UTC). Nothing is computed from them.
The text is escaped like every stored text
(:func:`~mrfoundry.report.html.escape_bidi_closed`); line breaks are kept by an inline
``white-space: pre-wrap`` style.
"""

from mrfoundry.project import Project
from mrfoundry.report.html import escape_bidi_closed as _e

__all__ = ["remarks_section"]


def remarks_section(project: Project) -> str:
    """Return the ``<h2>Remarks</h2>`` section for the remarks of ``project``."""
    if not project.remarks:
        return "<h2>Remarks</h2><p>No remarks of the caster are stored in this project.</p>"
    items = "".join(
        f'<li><time datetime="{_e(remark.created_at.isoformat())}">'
        f"{_e(remark.created_at.isoformat())}</time>"
        f'<p style="white-space:pre-wrap">{_e(remark.text)}</p></li>'
        for remark in project.remarks
    )
    return f"<h2>Remarks</h2><ol>{items}</ol>"
