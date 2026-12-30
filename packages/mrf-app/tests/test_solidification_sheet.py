"""Writing the page of a solidification run to a file.

The pages here are short texts: ``test_solidification_job.py`` has the tests of the real ones, which
the child process makes.
"""

import os
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import pytest

from mrfoundry.app.report_export import OutputIsProjectFileError
from mrfoundry.app.solidification_job import (
    SolidificationEstimate,
    SolidificationOutcome,
    SolidificationRequest,
)
from mrfoundry.app.solidification_sheet import (
    SheetFailure,
    SolidificationSheet,
    _source_file,
    write_solidification_sheet,
)
from mrfoundry.project import LoadedProject, Project, Provenance, ProvenanceStep

SCREEN = "<!DOCTYPE html><title>t</title><p>screen \N{DEGREE SIGN}C</p>"
PRINT = "<!DOCTYPE html><title>t</title><p>print \N{DEGREE SIGN}C</p>"
FILES = (
    "cube.mrcast",
    "in.toml",
    "riser.stl",
    "r.h5",
    "r-2.h5",
    "profile/profile.toml",
    "public/a.toml",
)


class Run:
    """The files of a run, and its outcome."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        for name in FILES:
            (folder / name).parent.mkdir(exist_ok=True)
            (folder / name).write_text(name, "utf-8")
        request = SolidificationRequest(
            folder / "cube.mrcast", folder / "in.toml", folder / "profile", folder / "public"
        )
        names = ("cube.mrcast", "in.toml", "riser.stl", "profile")
        self.estimate = SolidificationEstimate(
            request=request,
            estimate=None,
            warnings=(),
            missing=(),
            stop_when_solid=True,
            hashes=tuple((folder / name, "0") for name in names),
        )
        self.outcome = SolidificationOutcome(
            rows=cast(Any, None),  # not used
            warnings=(),
            sheet=SolidificationSheet(SCREEN, PRINT),
            results=folder / "r-2.h5",
            requested_results=folder / "r.h5",
        )

    def write(self, output: Path, **options: Any) -> None:
        write_solidification_sheet(self.outcome, self.estimate, output, **options)

    def snapshot(self) -> dict[str, bytes]:
        paths = (path for path in self.folder.rglob("*") if path.is_file())
        return {str(path.relative_to(self.folder)): path.read_bytes() for path in paths}


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def _fake_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    renderer = ModuleType("mrfoundry.app.report_pdf")
    setattr(renderer, "html_to_pdf_bytes", lambda html: b"%PDF" + html.encode())  # noqa: B010
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)


@pytest.mark.parametrize("name", ["page.html", "page.htm", "page"])
def test_html_is_the_page_for_the_screen(run: Run, name: str) -> None:
    run.write(run.folder / name)

    assert (run.folder / name).read_bytes() == SCREEN.encode("utf-8")


@pytest.mark.parametrize("name", ["page.pdf", "page.PDF"])
def test_a_pdf_is_made_from_the_page_for_print(
    run: Run, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_renderer(monkeypatch)

    run.write(run.folder / name)

    assert (run.folder / name).read_bytes() == b"%PDF" + PRINT.encode()


@pytest.mark.usefixtures("pdf_fonts")
def test_a_real_pdf(run: Run) -> None:
    run.write(run.folder / "page.pdf")

    assert (run.folder / "page.pdf").read_bytes().startswith(b"%PDF-")


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("cube.mrcast", "differ from the project file"),
        ("in.toml", "differ from the input file"),
        ("riser.stl", "differ from the model of a body"),
        ("r.h5", "differ from the results file"),
        ("r-2.h5", "differ from the results file"),
        ("other.mrcast", "suffix of a project"),
        ("profile/profile.toml", "folder with materials"),
        ("profile/page.html", "folder with materials"),
        ("profile", "folder with materials"),
        ("public/page.html", "folder with materials"),
    ],
)
@pytest.mark.parametrize("linked", [False, True])
def test_no_file_of_the_run_is_replaced(run: Run, name: str, error: str, linked: bool) -> None:
    output = run.folder / name
    if linked:
        if sys.platform == "win32":
            pytest.skip("needs symbolic links")
        output = run.folder / "link.html"
        output.symlink_to(run.folder / name)
    before = run.snapshot()

    with pytest.raises(ValueError, match=error) as caught:
        run.write(output, overwrite=True)

    assert isinstance(caught.value, OutputIsProjectFileError) == (name == "cube.mrcast")
    assert run.snapshot() == before


def test_the_page_of_a_run_without_a_results_file_is_written(run: Run) -> None:
    run.outcome = replace(run.outcome, results=None)

    run.write(run.folder / "page.html")

    assert (run.folder / "page.html").read_bytes() == SCREEN.encode("utf-8")
    # The save failed, so the file of an earlier run is still there.
    with pytest.raises(ValueError, match="differ from the results file"):
        run.write(run.folder / "r.h5", overwrite=True)
    assert (run.folder / "r.h5").read_bytes() == b"r.h5"


def test_an_old_file_is_replaced_only_when_the_caller_says_so(run: Run) -> None:
    output = run.folder / "page.html"
    output.write_text("old", "utf-8")

    with pytest.raises(FileExistsError) as caught:
        run.write(output)
    assert caught.value.filename == str(output)
    assert output.read_text("utf-8") == "old"

    run.write(output, overwrite=True)
    assert output.read_bytes() == SCREEN.encode("utf-8")


def test_an_error_leaves_the_old_file_and_no_other(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = run.folder / "page.html"
    output.write_text("old", "utf-8")
    before = run.snapshot()

    def fail(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="No space left") as caught:
        run.write(output, overwrite=True)

    assert caught.value.filename == str(output)
    assert run.snapshot() == before


def test_a_run_without_a_page_says_why(run: Run) -> None:
    run.outcome = replace(run.outcome, sheet=SheetFailure("ValueError: no page today", "..."))

    with pytest.raises(ValueError, match="no page to write: ValueError: no page today"):
        run.write(run.folder / "page.html")

    assert not (run.folder / "page.html").exists()


SHA256, PATH = "a" * 64, "input/o_ysko.step"


def _step(source_file: object, **changes: Any) -> ProvenanceStep:
    """An import step of the model of the run, unless ``changes`` say otherwise."""
    given = {"name": "import", "sha256": SHA256, "outputs": [PATH], **changes}
    return ProvenanceStep(
        name=given["name"],
        timestamp=datetime(2026, 12, 30, tzinfo=UTC),
        parameters=cast(Any, {"source_file": source_file, "source_sha256": given["sha256"]}),
        outputs=given["outputs"],
    )


@pytest.mark.parametrize(
    ("steps", "name"),
    [
        ([_step("mine.step")], "mine.step"),
        ([_step("mine.step"), _step("mine.step")], "mine.step"),
        # Another content, another file of the project, or another step.
        ([_step("mine.step"), _step("other.step", sha256="b" * 64)], "mine.step"),
        ([_step("other.step", outputs=["input/b.step"]), _step("mine.step")], "mine.step"),
        ([_step("mine.step"), _step("other.step", name="analysis")], "mine.step"),
        ([_step("other.step", sha256="b" * 64)], None),
        ([_step("other.step", outputs=[])], None),
        # Nothing says which of the two it was.
        ([_step("first.step"), _step("second.step")], None),
        ([_step(None)], None),
        ([_step("")], None),
        ([_step(7)], None),
        ([], None),
    ],
)
def test_the_original_name_comes_from_the_import_of_the_model_of_the_run(
    steps: list[ProvenanceStep], name: str | None
) -> None:
    now = datetime(2026, 12, 30, tzinfo=UTC)
    project = LoadedProject(
        project=Project(name="p", created_at=now, modified_at=now),
        provenance=Provenance(steps=steps),
        files={},
    )
    run = SimpleNamespace(provenance={"model": {"path": PATH, "sha256": SHA256}})

    assert _source_file(project, cast(Any, run)) == name
