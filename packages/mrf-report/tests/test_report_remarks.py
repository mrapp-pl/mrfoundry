"""The Remarks section shows the caster's remarks escaped, and Polish text survives."""

from datetime import UTC, datetime
from pathlib import Path

from mrfoundry.project import CasterRemark, Project, Provenance, load_project, save_project
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
POLISH = "Zalać od dołu; żeliwo sferoidalne, wlew zażółć gęślą jaźń."


def _file(tmp_path: Path, remarks: tuple[CasterRemark, ...]) -> Path:
    project = Project(name="p", created_at=NOW, modified_at=NOW, remarks=remarks)
    path = tmp_path / "p.mrcast"
    save_project(project, path, {}, provenance=Provenance())
    return path


def test_remarks_round_trip_with_polish_characters(tmp_path: Path) -> None:
    path = _file(tmp_path, (CasterRemark(text=POLISH, created_at=NOW),))
    loaded = load_project(path)
    assert loaded.project.remarks == (CasterRemark(text=POLISH, created_at=NOW),)
    page = render_project_file(path)
    assert POLISH in page
    assert "<h2>Remarks</h2>" in page
    assert "2026-01-02T03:04:05+00:00" in page


def test_remark_text_is_escaped(tmp_path: Path) -> None:
    text = "<script>alert('x')</script> & \"q\""
    page = render_project_file(_file(tmp_path, (CasterRemark(text=text, created_at=NOW),)))
    assert "<script>" not in page
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; &quot;q&quot;" in page


def test_an_open_bidi_override_does_not_reach_the_text_after_the_remark(tmp_path: Path) -> None:
    remark = CasterRemark(text="left \u202eright", created_at=NOW)
    page = render_project_file(_file(tmp_path, (remark,)))
    assert "left \u202eright\u202c</p>" in page


def test_no_remarks_says_so_and_integrity_stays_last(tmp_path: Path) -> None:
    page = render_project_file(_file(tmp_path, ()))
    assert "No remarks of the caster are stored" in page
    assert page.index("<h2>Remarks</h2>") < page.index("<h2>Hashes</h2>")
    remarks = (CasterRemark(text="a", created_at=NOW), CasterRemark(text="b", created_at=NOW))
    page = render_project_file(_file(tmp_path, remarks))
    assert page.index("<h2>Remarks</h2>") < page.index("<h2>Hashes</h2>")
    assert page.index(">a</p>") < page.index(">b</p>")
