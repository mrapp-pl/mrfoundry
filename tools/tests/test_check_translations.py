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


def _failing_tool(tmp_path: Path, tool: ModuleType, name: str) -> Path:
    """Write a script that prints ``broken`` to stderr and exits with 1; return its path."""
    fails = tmp_path / (f"{name}.cmd" if tool.sys.platform == "win32" else f"{name}.sh")
    if tool.sys.platform == "win32":
        fails.write_text("@echo broken 1>&2\r\n@exit /b 1\r\n", encoding="ascii")
    else:
        fails.write_text("#!/bin/sh\necho broken >&2\nexit 1\n", encoding="ascii")
        fails.chmod(0o755)
    return fails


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


@pytest.mark.parametrize("blank", ["   ", "\n", "\t \n  "])
def test_a_whitespace_only_translation_is_reported_as_empty(tmp_path: Path, blank: str) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, [("Open", "Otwórz", ""), ("Close", blank, "")])
    problems = tool.check_directory(i18n)
    assert problems == [f"{i18n / 'app_pl.ts'}: Panel: 'Close' has an empty translation"]
    assert tool.main([str(i18n)]) == 1


_NESTED_CODE = """
    def save(self):
        return f"{f'{self.tr("Save")}'} {self.tr("Save")}"
"""

_OTHER_CALLS_CODE = """
    def save(self, name, table):
        text = self.tr("Open")
        self.log(f"{name.translate(table)} {self.painter.translate(1, 2)}")
        return f"{text} {self.trim('Save')} {self.texts()[0]('Save')}"
"""


@pytest.mark.parametrize(
    "call",
    [
        "self.tr('Save')",
        "tr('Save')",
        "QCoreApplication.translate('Panel', 'Save')",
        "QT_TR_NOOP('Save')",
        "QT_TRANSLATE_NOOP('Panel', 'Save')",
        "', '.join([self.tr('Save')])",
    ],
)
def test_a_tr_call_in_an_f_string_is_reported(tmp_path: Path, call: str) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    module = i18n.parent / "panel.py"
    module.write_text(f'{_CODE}\n    def save(self):\n        return f"{{{call}}} (*)"\n')
    (problem,) = tool.check_directory(i18n)
    assert problem.startswith(f"{module}:9:")
    assert "'Save') is inside an f-string" in problem
    assert tool.main([str(i18n)]) == 1


def test_a_tr_call_in_a_nested_f_string_is_reported_once(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    module = i18n.parent / "panel.py"
    module.write_text(_CODE + _NESTED_CODE)
    problems = tool.check_directory(i18n)
    assert [problem.split(": ")[0] for problem in problems] == [
        f"{module}:9:22",
        f"{module}:9:42",
    ]


def test_other_calls_in_an_f_string_pass(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    (i18n.parent / "panel.py").write_text(_CODE + _OTHER_CALLS_CODE)
    assert tool.check_directory(i18n) == []


def test_a_module_that_is_not_valid_python_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    module = i18n.parent / "broken.py"
    module.write_text("def (:\n")
    assert any(
        problem.startswith(f"{module}: is not valid Python: ")
        for problem in tool.check_directory(i18n)
    )


def test_a_module_that_cannot_be_read_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    module = i18n.parent / "broken.py"
    module.mkdir()
    assert any(
        problem.startswith(f"{module}: cannot be read: ") for problem in tool.check_directory(i18n)
    )


_PLURAL_CODE = """from PySide6.QtWidgets import QWidget


class Panel(QWidget):
    def texts(self, n: int) -> list[str]:
        return [self.tr("%n file(s)", "", n)]
"""


def _plural_app(tmp_path: Path, translation: str) -> Path:
    """Write an app module with one plural ``tr()`` text and a Polish ``.ts`` file for it.

    ``translation`` is the content of the ``<translation>`` element. Return the ``i18n``
    directory.
    """
    app = tmp_path / "app"
    i18n = app / "i18n"
    i18n.mkdir(parents=True)
    (app / "panel.py").write_text(_PLURAL_CODE, encoding="utf-8")
    (i18n / "app_pl.ts").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        '<TS version="2.1" language="pl" sourcelanguage="en">\n'
        "    <context>\n        <name>Panel</name>\n"
        '        <message numerus="yes">\n'
        "            <source>%n file(s)</source>\n"
        f"            <translation>{translation}</translation>\n"
        "        </message>\n    </context>\n</TS>\n",
        encoding="utf-8",
    )
    return i18n


def _numerus(*forms: str) -> str:
    """Return ``<numerusform>`` lines laid out as pyside6-lupdate writes them."""
    lines = "".join(f"\n                <numerusform>{form}</numerusform>" for form in forms)
    return f"{lines}\n            "


def test_a_translated_plural_message_passes(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _plural_app(tmp_path, _numerus("%n plik", "%n pliki", "%n plików"))
    assert tool.check_directory(i18n) == []


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_plural_form_is_reported_as_empty(tmp_path: Path, blank: str) -> None:
    tool = _load_tool()
    i18n = _plural_app(tmp_path, _numerus("%n plik", blank, "%n plików"))
    problems = tool.check_directory(i18n)
    assert problems == [f"{i18n / 'app_pl.ts'}: Panel: '%n file(s)' has an empty translation"]


def _app_with(tmp_path: Path, calls: str, messages: str, language: str = "pl_PL") -> Path:
    """Write an app module that returns ``[calls]`` and a ``.ts`` file with ``messages``.

    ``messages`` is the XML of the ``<message>`` elements. Return the ``i18n`` directory.
    """
    i18n = tmp_path / "app" / "i18n"
    i18n.mkdir(parents=True)
    (i18n.parent / "panel.py").write_text(
        "from PySide6.QtWidgets import QWidget\n\n\nclass Panel(QWidget):\n"
        f"    def texts(self, n: int) -> list[str]:\n        return [{calls}]\n",
        encoding="utf-8",
    )
    (i18n / "app_pl.ts").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        f'<TS version="2.1" language="{language}" sourcelanguage="en">\n'
        f"<context>\n<name>Panel</name>\n{messages}</context>\n</TS>\n",
        encoding="utf-8",
    )
    return i18n


def _open(translation: str, attributes: str = "", comment: str = "", kind: str = "") -> str:
    """Return the XML of a message with the source text ``Open``."""
    comment_xml = f"<comment>{comment}</comment>" if comment else ""
    type_xml = f' type="{kind}"' if kind else ""
    return (
        f"<message{attributes}><source>Open</source>{comment_xml}"
        f"<translation{type_xml}>{translation}</translation></message>\n"
    )


_PLURAL = ' numerus="yes"'
_PLAIN_CALL = 'self.tr("Open")'
_VERB_CALL = 'self.tr("Open", "verb")'
_PLURAL_CALL = 'self.tr("Open", "", n)'


@pytest.mark.parametrize(
    ("calls", "messages", "expected"),
    [
        pytest.param(
            f"{_PLAIN_CALL}, {_VERB_CALL}",
            _open("Otwarte"),
            "'Open' (disambiguation 'verb') is in the code but not in the file",
            id="missing disambiguation",
        ),
        pytest.param(
            _PLAIN_CALL,
            _open("Otwarte") + _open("Otwórz", comment="verb"),
            "'Open' (disambiguation 'verb') is no longer in the code",
            id="disambiguation gone from the code",
        ),
        pytest.param(
            _PLURAL_CALL,
            _open("Otwarte"),
            "'Open' is not a plural in the file, but pyside6-lupdate reads a plural in the code",
            id="plural only in the code",
        ),
        pytest.param(
            _PLAIN_CALL,
            _open(_numerus("a", "b", "c"), _PLURAL),
            "'Open' is a plural in the file, "
            "but pyside6-lupdate does not read a plural in the code",
            id="plural only in the file",
        ),
        pytest.param(
            _PLURAL_CALL,
            _open(_numerus("a"), _PLURAL),
            "'Open' has 1 plural form(s), the language needs 3",
            id="one form of three",
        ),
        pytest.param(
            _PLURAL_CALL,
            _open(_numerus("a", "b", "c"), _PLURAL) + _open("Otwarte"),
            "'Open' is not a plural in the file, but pyside6-lupdate reads a plural in the code",
            id="second message with the same text",
        ),
        pytest.param(
            f"{_PLAIN_CALL}, {_PLURAL_CALL}",
            _open(_numerus("a", "b", "c"), _PLURAL),
            "'Open' is a plural in the file, "
            "but pyside6-lupdate does not read a plural in the code",
            id="one text with and without a number",
        ),
        pytest.param(
            _VERB_CALL,
            _open("a") + _open("b") + _open("c", comment="verb"),
            "'Open' is no longer in the code",
            id="two gone messages with the same text",
        ),
    ],
)
def test_a_message_unlike_the_code_is_reported(
    tmp_path: Path, calls: str, messages: str, expected: str
) -> None:
    tool = _load_tool()
    i18n = _app_with(tmp_path, calls, messages)
    assert tool.check_directory(i18n) == [f"{i18n / 'app_pl.ts'}: Panel: {expected}"]
    assert tool.main([str(i18n)]) == 1


def test_the_same_text_with_and_without_a_disambiguation_passes(tmp_path: Path) -> None:
    tool = _load_tool()
    messages = _open("Otwarte") + _open("Otwórz", comment="verb")
    i18n = _app_with(tmp_path, f"{_PLAIN_CALL}, {_VERB_CALL}", messages)
    assert tool.check_directory(i18n) == []


def test_a_plural_with_a_disambiguation_passes(tmp_path: Path) -> None:
    tool = _load_tool()
    messages = _open("Otwarte") + _open(_numerus("a", "b", "c"), _PLURAL, comment="verb")
    i18n = _app_with(tmp_path, f'{_PLAIN_CALL}, self.tr("Open", "verb", n)', messages)
    assert tool.check_directory(i18n) == []


def test_the_number_of_plural_forms_depends_on_the_language(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app_with(tmp_path, _PLURAL_CALL, _open(_numerus("a"), _PLURAL), language="ja")
    assert tool.check_directory(i18n) == []


def test_a_gone_message_is_reported_once_when_its_text_is_a_plural_again(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _app_with(tmp_path, _PLURAL_CALL, _open("Otwarte", kind="vanished"))
    assert tool.check_directory(i18n) == [
        f"{i18n / 'app_pl.ts'}: Panel: 'Open' is no longer in the code (vanished)"
    ]


def test_a_directory_without_ts_files_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    problems = tool.check_directory(tmp_path)
    assert problems == [f"{tmp_path}: no .ts files"]
    assert tool.main([str(tmp_path)]) == 1


def test_a_failing_lrelease_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    real = tool._qt_tool
    fails = _failing_tool(tmp_path, tool, "fail")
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
    fails = _failing_tool(tmp_path, tool, "fail")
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

    def broken_copy(source: Path, _root: object, _code: list[Path], tmp_dir: Path) -> Path:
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

    def broken_copy(source: Path, _root: object, _code: list[Path], tmp_dir: Path) -> Path:
        updated = tmp_dir / source.name
        updated.write_text("garbage\n", encoding="utf-8")
        return updated

    monkeypatch.setattr(tool, "_updated_copy", broken_copy)
    problems = tool.check_directory(i18n)
    assert len(problems) == 2
    assert "'Open' is not finished (unfinished)" in problems[0]
    assert "the file written by pyside6-lupdate: is not valid XML: " in problems[1]


def _second_file(i18n: Path) -> Path:
    """Add a German ``.ts`` file with an empty translation next to the Polish one."""
    polish = (i18n / "app_pl.ts").read_text(encoding="utf-8")
    german = i18n / "app_de.ts"
    german.write_text(
        polish.replace('language="pl"', 'language="de"')
        .replace("Otwórz", "Öffnen")
        .replace("Zamknij", ""),
        encoding="utf-8",
    )
    return german


@pytest.mark.parametrize("missing", ["pyside6-lupdate", "pyside6-lrelease"])
def test_a_missing_qt_tool_is_reported_without_a_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    missing: str,
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    german = _second_file(i18n)
    real = tool._qt_tool

    def qt_tool(name: str) -> str:
        if name == missing:
            raise FileNotFoundError(f"{name} not found; run `uv sync` first")
        return str(real(name))

    monkeypatch.setattr(tool, "_qt_tool", qt_tool)
    cause = f"cannot run {missing}: {missing} not found; run `uv sync` first"
    expected = [
        f"{german}: Panel: 'Close' has an empty translation",
        f"{german}: {cause}",
        f"{i18n / 'app_pl.ts'}: {cause}",
    ]
    assert tool.check_directory(i18n) == expected
    assert tool.main([str(i18n)]) == 1
    err = capsys.readouterr().err
    assert all(f"error: {problem}" in err for problem in expected)
    assert "Traceback" not in err


def test_missing_qt_tools_give_one_line_per_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)

    def qt_tool(name: str) -> str:
        raise FileNotFoundError(f"{name} not found; run `uv sync` first")

    monkeypatch.setattr(tool, "_qt_tool", qt_tool)
    assert tool.check_directory(i18n) == [
        f"{i18n / 'app_pl.ts'}: cannot run pyside6-lupdate: "
        "pyside6-lupdate not found; run `uv sync` first"
    ]


def test_a_qt_tool_that_cannot_start_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    not_a_program = tmp_path / "not-a-program"
    not_a_program.mkdir()
    real = tool._qt_tool
    monkeypatch.setattr(
        tool,
        "_qt_tool",
        lambda name: str(not_a_program) if name == "pyside6-lrelease" else real(name),
    )
    problems = tool.check_directory(i18n)
    assert len(problems) == 1
    assert problems[0].startswith(f"{i18n / 'app_pl.ts'}: cannot run pyside6-lrelease: ")


def test_a_copy_error_is_reported_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    german = _second_file(i18n)
    polish = i18n / "app_pl.ts"
    real_copy = tool.shutil.copyfile

    def copyfile(source: Path, target: Path) -> object:
        if Path(source) == polish:
            raise PermissionError(13, "Permission denied", str(target))
        return real_copy(source, target)

    monkeypatch.setattr(tool.shutil, "copyfile", copyfile)
    problems = tool.check_directory(i18n)
    assert problems[0] == f"{german}: Panel: 'Close' has an empty translation"
    assert len(problems) == 2
    assert problems[1].startswith(f"{polish}: cannot be copied to ")
    assert problems[1].endswith(": Permission denied")
    assert tool.main([str(i18n)]) == 1
    err = capsys.readouterr().err
    assert f"error: {polish}: cannot be copied to " in err
    assert "Traceback" not in err


def test_each_ts_file_is_parsed_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    i18n = _app(tmp_path, COMPLETE)
    parsed: list[Path] = []
    real_parse = tool.ET.parse

    def parse(path: Path) -> object:
        parsed.append(Path(path))
        return real_parse(path)

    monkeypatch.setattr(tool.ET, "parse", parse)
    assert tool.check_directory(i18n) == []
    assert parsed.count(i18n / "app_pl.ts") == 1
