"""The "Remarks" section of the HTML report: the caster's free-text remarks.

The remarks are stored in ``project.json`` (``Project.remarks``). The report shows them as
stored, oldest first, with the time each was written (UTC). Nothing is computed from them.
The text is HTML-escaped; line breaks are kept by an inline
``white-space: pre-wrap`` style.
"""

import html

from mrfoundry.project import Project


def remarks_section(project: Project) -> str:
    """Return the ``<h2>Remarks</h2>`` section for the remarks of ``project``."""
    if not project.remarks:
        return "<h2>Remarks</h2><p>No remarks of the caster are stored in this project.</p>"
    items = "".join(
        f'<li><time datetime="{html.escape(remark.created_at.isoformat(), quote=True)}">'
        f"{html.escape(remark.created_at.isoformat(), quote=True)}</time>"
        f'<p style="white-space:pre-wrap">{html.escape(remark.text, quote=True)}</p></li>'
        for remark in project.remarks
    )
    return f"<h2>Remarks</h2><ol>{items}</ol>"
