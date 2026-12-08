"""Report number audit (N4, WIP): classify every number in a report for "every number has a source".

Not implemented yet. Plan: render a project with ``mrfoundry.report.render_project_file``,
extract every number from the HTML text and classify it as (a) measured with ``data-si``,
(b) method result with a row in "Sources and validity ranges" (key or ``TODO(source)``),
(c) identifier, (d) unclassified. Output JSON and a Markdown table. No change to ``html.py``.
"""

from __future__ import annotations

raise SystemExit("report_number_audit.py: not implemented yet (WIP)")
