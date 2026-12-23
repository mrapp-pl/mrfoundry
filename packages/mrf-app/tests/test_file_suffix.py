"""Names such as ``..pdf`` have a suffix on every Python version (#1858).

From Python 3.14 on, ``pathlib`` ignores all leading dots of a name when it looks for the
suffix. Every test here runs twice: with ``pathlib`` as installed, and with the rules of
Python 3.14 patched in, so that code which reads ``PurePath.suffix`` or ``stem`` fails here on
Python 3.13 too.
"""

import io
from collections.abc import Callable, Iterator
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import cli
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.app.report_export import report_format

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow


def _suffix_on_3_14(path: PurePath) -> str:
    """The suffix as Python 3.14 documents it: leading dots are ignored."""
    _, dot, last = path.name.lstrip(".").rpartition(".")
    return dot + last if dot else ""


@pytest.fixture(params=["as installed", "as on 3.14"], autouse=True)
def pathlib_rules(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.param == "as on 3.14":
        monkeypatch.setattr(PurePath, "suffix", property(_suffix_on_3_14))
        monkeypatch.setattr(
            PurePath, "stem", property(lambda path: path.name.removesuffix(_suffix_on_3_14(path)))
        )


def _run(*args: str | Path) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([str(a) for a in args])
    return code, err.getvalue()


@pytest.fixture
def model(tmp_path: Path) -> Path:
    import trimesh

    path = tmp_path / "x.stl"
    trimesh.creation.box(extents=[10.0, 10.0, 10.0]).export(path, file_type="stl")
    return path


@pytest.fixture
def project(model: Path) -> Path:
    path = model.with_name("x.mrcast")
    code, err = _run("import", model, "--unit", "mm", "-o", path)
    assert code == cli.EXIT_OK, err
    return path


@pytest.mark.parametrize(
    ("name", "stem", "suffix"),
    [
        ("..stl", ".", ".stl"),
        ("...stl", "..", ".stl"),
        ("..PDF", ".", ".PDF"),
        ("x..stl", "x.", ".stl"),
        ("a.tar.gz", "a.tar", ".gz"),
        (".a.stl", ".a", ".stl"),
        (".stl", ".stl", ""),
        ("stl", "stl", ""),
        ("x.", "x.", ""),
        ("..", "..", ""),
        ("", "", ""),
    ],
)
def test_the_suffix_and_the_stem_are_those_of_python_3_13(
    name: str, stem: str, suffix: str
) -> None:
    for path in (PurePosixPath("a.b", name), PureWindowsPath("a.b", name)) if name else (Path(),):
        assert (file_stem(path), file_suffix(path)) == (stem, suffix)


@pytest.mark.parametrize("name", ["..mrcast", "..MRCAST", "dir/..mrcast", "...mrcast"])
def test_a_project_name_keeps_its_suffix(name: str) -> None:
    assert project_output_path(Path(name)) == Path(name)


@pytest.mark.parametrize("name", ["..step", "..STP", "dir/..step"])
def test_a_step_name_keeps_its_suffix(name: str) -> None:
    from mrfoundry.app.main_window_step import step_output_path

    assert step_output_path(Path(name)) == Path(name)


def test_the_suggested_step_name_drops_the_project_suffix() -> None:
    from mrfoundry.app.main_window_step import step_suggested_path

    assert step_suggested_path(Path("d/..mrcast")) == Path("d/.-export.step")
    assert step_suggested_path(Path("d/x.mrcast")) == Path("d/x-export.step")


def test_the_report_format_follows_the_suffix() -> None:
    assert report_format(Path("..pdf")) == "pdf"
    assert report_format(Path("..PDF")) == "pdf"
    assert report_format(Path("..html")) == "html"
    assert report_format(Path(".pdf")) == "html"  # just the suffix: unchanged


@pytest.mark.gui
@pytest.mark.usefixtures("pdf_fonts")
def test_report_writes_a_pdf_for_a_pdf_name(project: Path) -> None:
    output = project.with_name("..pdf")
    code, err = _run("report", project, "-o", output)
    assert code == cli.EXIT_OK, err
    assert output.read_bytes().startswith(b"%PDF")


def test_import_writes_the_project_under_the_given_name(model: Path) -> None:
    code, err = _run("import", model, "--unit", "mm", "-o", model.with_name("..mrcast"))
    assert code == cli.EXIT_OK, err
    assert sorted(p.name for p in model.parent.iterdir()) == ["..mrcast", "x.stl"]


@pytest.mark.parametrize("name", ["..stl", "..vtk"])
def test_mesh_writes_the_surface_in_the_format_of_the_name(project: Path, name: str) -> None:
    output, reference = project.with_name(name), project.with_name("s" + name[1:])
    for path in (output, reference):
        code, err = _run("mesh", project, "--spacing-mm", "2", "--surface-out", path)
        assert code == cli.EXIT_OK, err
    assert output.read_bytes() == reference.read_bytes()


@pytest.mark.gui
def test_a_dropped_project_is_opened_as_a_project(tmp_path: Path) -> None:
    from PySide6.QtCore import QMimeData, QUrl

    from mrfoundry.app.main_window_drop import DropKind, DroppedFile, dropped_file

    path = tmp_path / "..mrcast"
    path.write_bytes(b"")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    assert dropped_file(mime) == DroppedFile(path, DropKind.PROJECT)


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en")
    yield created
    dispose_window(qapp, created)


@pytest.mark.gui
def test_a_report_name_keeps_its_suffix(window: "MainWindow") -> None:
    html, pdf = window.report_file_filters()
    assert window.report_output_path(Path("..pdf"), html) == Path("..pdf")
    assert window.report_output_path(Path("..htm"), pdf) == Path("..htm")
    # The suggested name left unchanged under the PDF filter: ``.html`` is replaced.
    assert window.report_output_path(Path("d/..html"), pdf, "..html") == Path("d/..pdf")


@pytest.mark.gui
def test_the_dialogs_suggest_a_name_with_the_suffix_replaced(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    suggested: list[str] = []

    def cancel(_parent: object, _title: str, start: str, *_args: object) -> tuple[str, str]:
        suggested.append(Path(start).name)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancel)
    model = tmp_path / "..stl"

    assert window.ask_project_target(model) is None
    # The reader of ``..stl`` is not part of this test, so the opened model is a stand-in.
    with monkeypatch.context() as patch:
        patch.setattr(window, "_import_result", SimpleNamespace(source_path=model))
        assert not window.save_as_dialog()
        patch.setattr(window, "_project_path", tmp_path / "..mrcast")
        patch.setattr(window, "_loaded_project", SimpleNamespace())
        assert not window.export_report_dialog()

    assert suggested == ["..mrcast", "..mrcast", "..html"]
