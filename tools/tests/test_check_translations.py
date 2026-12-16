"""Tests for ``tools/check_translations.py``."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_translations.py"

_CODE = """from PySide6.QtWidgets import QWidget


class Panel(QWidget):
    def texts(self) -> list[str]:
        return [self.tr("Open"), self.tr("Close")]
"""

_MESSAGE = """        <message>
            <source>{source}</source>
            <translation{attributes}>{translation}</translation>
        </message>
"""


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_translations", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _app(tmp_path: Path, messages: list[tuple[str, str, str]]) -> Path:
    """Write a small app module and a Polish ``.ts`` file; return the ``i18n`` directory.

    ``messages`` holds ``(source, translation, type attribute or "")`` tuples.
    """
    app = tmp_path / "app"
    i18n = app / "i18n"
    i18n.mkdir(parents=True)
    (app / "panel.py").write_text(_CODE, encoding="utf-8")
    body = "".join(
        _MESSAGE.format(
            source=source,
            translation=translation,
            attributes=f' type="{kind}"' if kind else "",
        )
        for source, translation, kind in messages
    )
    (i18n / "app_pl.ts").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        '<TS version="2.1" language="pl" sourcelanguage="en">\n'
        f"    <context>\n        <name>Panel</name>\n{body}    </context>\n</TS>\n",
        encoding="utf-8",
    )
    return i18n


COMPLETE = [("Open", "Otwórz", ""), ("Close", "Zamknij", "")]


def test_the_app_translations_are_complete() -> None:
    tool = _load_tool()
    assert tool.main([]) == 0


def test_a_complete_file_passes(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    assert tool.check_directory(i18n) == []
    assert tool.main([str(i18n)]) == 0


def test_a_text_missing_from_the_file_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    problems = tool.check_directory(_app(tmp_path, COMPLETE[:1]))
    assert len(problems) == 1
    assert "'Close' is in the code but not in the file" in problems[0]


def test_a_text_gone_from_the_code_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    problems = tool.check_directory(_app(tmp_path, [*COMPLETE, ("Save", "Zapisz", "")]))
    assert len(problems) == 1
    assert "'Save' is no longer in the code" in problems[0]


@pytest.mark.parametrize("kind", ["vanished", "obsolete"])
def test_a_message_marked_gone_is_reported(tmp_path: Path, kind: str) -> None:
    tool = _load_tool()
    problems = tool.check_directory(_app(tmp_path, [*COMPLETE, ("Save", "Zapisz", kind)]))
    assert problems == [
        f"{tmp_path / 'app/i18n/app_pl.ts'}: Panel: 'Save' is no longer in the code ({kind})"
    ]


def test_unfinished_and_empty_translations_are_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, [("Open", "Otwórz", "unfinished"), ("Close", "", "")])
    problems = tool.check_directory(i18n)
    assert len(problems) == 2
    assert "'Open' is not finished (unfinished)" in problems[0]
    assert "'Close' has an empty translation" in problems[1]
    assert tool.main([str(i18n)]) == 1


def test_a_directory_without_ts_files_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    problems = tool.check_directory(tmp_path)
    assert problems == [f"{tmp_path}: no .ts files"]
    assert tool.main([str(tmp_path)]) == 1


def test_a_failing_lrelease_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    real = tool._qt_tool
    fails = tmp_path / ("fail.cmd" if tool.sys.platform == "win32" else "fail.sh")
    if tool.sys.platform == "win32":
        fails.write_text("@echo broken 1>&2\r\n@exit /b 1\r\n", encoding="ascii")
    else:
        fails.write_text("#!/bin/sh\necho broken >&2\nexit 1\n", encoding="ascii")
        fails.chmod(0o755)
    monkeypatch.setattr(
        tool, "_qt_tool", lambda name: str(fails) if name == "pyside6-lrelease" else real(name)
    )
    problems = tool.check_directory(i18n)
    assert len(problems) == 1
    assert "pyside6-lrelease failed: broken" in problems[0]


def test_qt_tool_is_found_next_to_the_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    fake = tmp_path / "pyside6-lrelease"
    fake.write_text("", encoding="ascii")
    monkeypatch.setattr(tool.sys, "executable", str(tmp_path / "python"))
    assert tool._qt_tool("pyside6-lrelease") == str(fake)


def test_qt_tool_falls_back_to_path_and_fails_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool.sys, "executable", str(tmp_path / "python"))  # no tool there
    monkeypatch.setattr(tool.shutil, "which", lambda _name: "/somewhere/pyside6-lupdate")
    assert tool._qt_tool("pyside6-lupdate") == "/somewhere/pyside6-lupdate"
    monkeypatch.setattr(tool.shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="uv sync"):
        tool._qt_tool("pyside6-lupdate")


def test_a_file_that_is_not_xml_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    broken = i18n / "app_pl.ts"
    broken.write_text("not xml\n", encoding="utf-8")
    problems = tool.check_directory(i18n)
    assert len(problems) == 1
    assert problems[0].startswith(f"{broken}: is not valid XML: ")
    assert tool.main([str(i18n)]) == 1
    err = capsys.readouterr().err
    assert f"error: {broken}: is not valid XML" in err
    assert "Traceback" not in err


def test_a_failing_lupdate_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    real = tool._qt_tool
    fails = tmp_path / ("fail.cmd" if tool.sys.platform == "win32" else "fail.sh")
    if tool.sys.platform == "win32":
        fails.write_text("@echo broken 1>&2\r\n@exit /b 1\r\n", encoding="ascii")
    else:
        fails.write_text("#!/bin/sh\necho broken >&2\nexit 1\n", encoding="ascii")
        fails.chmod(0o755)
    monkeypatch.setattr(
        tool, "_qt_tool", lambda name: str(fails) if name == "pyside6-lupdate" else real(name)
    )
    problems = tool.check_directory(i18n)
    assert problems == [f"{i18n / 'app_pl.ts'}: pyside6-lupdate failed: broken"]
    assert tool.main([str(i18n)]) == 1


def test_a_directory_without_code_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    (i18n.parent / "panel.py").unlink()
    problems = tool.check_directory(i18n)
    assert problems == [
        f"{i18n.parent}: no *.py files, so the tr() texts of the code were not compared"
    ]
    assert tool.main([str(i18n)]) == 1


def test_a_broken_lupdate_output_is_reported_under_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)

    def broken_copy(source: Path, _code: list[Path], tmp_dir: Path) -> Path:
        updated = tmp_dir / source.name
        updated.write_text("garbage\n", encoding="utf-8")
        return updated

    monkeypatch.setattr(tool, "_updated_copy", broken_copy)
    problems = tool.check_directory(i18n)
    assert len(problems) == 1
    assert problems[0].startswith(
        f"{i18n / 'app_pl.ts'}: the file written by pyside6-lupdate: is not valid XML: "
    )


def test_a_ts_entry_that_cannot_be_read_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    (i18n / "app_de.ts").mkdir()
    problems = tool.check_directory(i18n)
    assert len(problems) == 1
    assert problems[0].startswith(f"{i18n / 'app_de.ts'}: cannot be read: ")


def _failing_tool(tmp_path: Path, tool: ModuleType, name: str) -> Path:
    """Write a script that prints ``broken`` to stderr and exits with 1; return its path."""
    fails = tmp_path / (f"{name}.cmd" if tool.sys.platform == "win32" else f"{name}.sh")
    if tool.sys.platform == "win32":
        fails.write_text("@echo broken 1>&2\r\n@exit /b 1\r\n", encoding="ascii")
    else:
        fails.write_text("#!/bin/sh\necho broken >&2\nexit 1\n", encoding="ascii")
        fails.chmod(0o755)
    return fails


def test_a_failing_lupdate_keeps_the_problems_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, [("Open", "Otwórz", ""), ("Close", "", "")])
    real = tool._qt_tool
    fails = _failing_tool(tmp_path, tool, "lupdate")
    monkeypatch.setattr(
        tool, "_qt_tool", lambda name: str(fails) if name == "pyside6-lupdate" else real(name)
    )
    source = i18n / "app_pl.ts"
    assert tool.check_directory(i18n) == [
        f"{source}: Panel: 'Close' has an empty translation",
        f"{source}: pyside6-lupdate failed: broken",
    ]


def test_lrelease_still_runs_when_lupdate_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    fails = _failing_tool(tmp_path, tool, "both")
    monkeypatch.setattr(tool, "_qt_tool", lambda _name: str(fails))
    source = i18n / "app_pl.ts"
    assert tool.check_directory(i18n) == [
        f"{source}: pyside6-lupdate failed: broken",
        f"{source}: pyside6-lrelease failed: broken",
    ]


def test_a_broken_lupdate_output_keeps_the_problems_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, [("Open", "Otwórz", "unfinished"), ("Close", "Zamknij", "")])

    def broken_copy(source: Path, _code: list[Path], tmp_dir: Path) -> Path:
        updated = tmp_dir / source.name
        updated.write_text("garbage\n", encoding="utf-8")
        return updated

    monkeypatch.setattr(tool, "_updated_copy", broken_copy)
    problems = tool.check_directory(i18n)
    assert len(problems) == 2
    assert "'Open' is not finished (unfinished)" in problems[0]
    assert "the file written by pyside6-lupdate: is not valid XML: " in problems[1]
