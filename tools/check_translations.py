"""Check that the app's Qt translation sources (``.ts``) are complete.

Only the ``.ts`` files are committed; the compiled ``.qm`` files are built from them (see
``mrfoundry.app.translation_build``). This check, run in CI, fails when a ``.ts`` file:

* misses a ``tr()`` source text of the code (``pyside6-lupdate`` would add it); the same text
  with another disambiguation (``<comment>``) is another message,
* has a plural message (``numerus="yes"``) for a text that ``pyside6-lupdate`` does not write as
  a plural, or the other way round,
* has a plural message with fewer forms than ``pyside6-lupdate`` writes for the language of the
  file,
* still holds a message whose source text is gone from the code (``vanished``/``obsolete``),
* has a message that is not translated (``unfinished``, or a translation that is empty or
  holds only whitespace),
* is not valid XML, or is not valid for ``pyside6-lupdate`` or ``pyside6-lrelease``.

The code is compared as ``pyside6-lupdate`` reads it. When the code uses one text both with and
without a number, it writes one message, a plural only if the first call it reads has a number;
give one of the calls a disambiguation. It does not update a file without a known ``language``,
so such a file is not compared with the code.

It also fails when the code has a ``tr()`` call inside an f-string: ``pyside6-lupdate`` misses
most of these calls, so the text could stay untranslated without any other problem reported.

A directory without ``.ts`` files, or without ``*.py`` modules to read the ``tr()`` texts
from, is a problem too: the check could not compare anything.

The ``tr()`` texts are read from every ``*.py`` module in the directory above the ``i18n``
directory, as in ``packages/mrf-app/tests/test_translations.py``.

Usage (from the repository root)::

    uv run python tools/check_translations.py [I18N_DIR ...]

Without arguments it checks ``packages/mrf-app/src/mrfoundry/app/i18n``. Exit code 0 when
every ``.ts`` file is complete, 1 otherwise.
"""

import ast
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple, TypeIs

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_I18N_DIRS = (REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/i18n",)
_DEFAULT_SOURCE_LANGUAGE = "en"
_GONE = ("vanished", "obsolete")
_TR_FUNCTIONS = ("tr", "QT_TR_NOOP", "QT_TRANSLATE_NOOP")


def _qt_tool(name: str) -> str:
    """Return the path of a PySide6 tool (next to the running Python, or on PATH)."""
    for candidate_name in (name, f"{name}.exe"):
        candidate = Path(sys.executable).parent / candidate_name
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if found is None:
        raise FileNotFoundError(f"{name} not found; run `uv sync` first")
    return found


class _CheckError(Exception):
    """A ``.ts`` file could not be checked; the message names the file and the reason."""


class _CheckEnded(_CheckError):
    """The check of a ``.ts`` file cannot go on (a Qt tool is missing, or a copy failed)."""


def _parse(ts_path: Path, reported_as: str | None = None) -> ET.Element:
    """Return the root element of a ``.ts`` file.

    Raise ``_CheckError`` when it cannot be read or is not XML. The message starts with
    ``reported_as`` when given (a temporary copy is reported under its source file).
    """
    try:
        return ET.parse(ts_path).getroot()
    except ET.ParseError as error:
        raise _CheckError(f"{reported_as or ts_path}: is not valid XML: {error}") from error
    except OSError as error:
        raise _CheckError(f"{reported_as or ts_path}: cannot be read: {error}") from error


class _Message(NamedTuple):
    """One message of a ``.ts`` file."""

    context: str
    source: str
    comment: str
    """The disambiguation, empty when the message has none."""
    is_plural: bool
    translation: ET.Element

    @property
    def key(self) -> tuple[str, str, str]:
        """What identifies the message, for ``pyside6-lupdate`` and for ``QTranslator``."""
        return self.context, self.source, self.comment

    @property
    def is_gone(self) -> bool:
        """Whether the message is marked as no longer in the code."""
        return self.translation.get("type") in _GONE

    @property
    def form_count(self) -> int:
        """The number of plural forms of the translation."""
        return len(self.translation.findall("numerusform"))

    def __str__(self) -> str:
        comment = f" (disambiguation {self.comment!r})" if self.comment else ""
        return f"{self.context}: {self.source!r}{comment}"


def _messages(root: ET.Element) -> list[_Message]:
    """Return every message of a ``.ts`` root."""
    result = []
    for context in root.iter("context"):
        name = context.findtext("name", default="")
        for message in context.iter("message"):
            translation = message.find("translation")
            if translation is None:
                translation = ET.Element("translation", {"type": "unfinished"})
            result.append(
                _Message(
                    context=name,
                    source=message.findtext("source", default=""),
                    comment=message.findtext("comment", default=""),
                    is_plural=message.get("numerus") == "yes",
                    translation=translation,
                )
            )
    return result


def _code_sources(i18n_dir: Path) -> list[Path]:
    return sorted(i18n_dir.parent.glob("*.py"))


def _is_tr_call(node: ast.AST) -> TypeIs[ast.Call]:
    """Return whether ``node`` is a call that marks a text for translation.

    ``translate`` counts only with a context and a text, one of them a string literal, as in
    ``QCoreApplication.translate``: ``str.translate`` takes one argument and
    ``QPainter.translate`` takes numbers.
    """
    if not isinstance(node, ast.Call):
        return False
    function = node.func
    if isinstance(function, ast.Attribute):
        name = function.attr
    elif isinstance(function, ast.Name):
        name = function.id
    else:
        return False
    if name == "translate":
        arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
        return len(arguments) > 1 and any(
            isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            for argument in arguments
        )
    return name in _TR_FUNCTIONS


def _tr_in_f_strings(path: Path) -> list[str]:
    """Return one message per ``tr()`` call inside an f-string of the module ``path``."""
    try:
        tree = ast.parse(path.read_bytes())
    except OSError as error:
        return [f"{path}: cannot be read: {error}"]
    except (SyntaxError, ValueError) as error:
        return [f"{path}: is not valid Python: {error}"]
    # By position: an f-string inside another one is walked twice.
    calls = {
        (node.lineno, node.col_offset): ast.unparse(node)
        for f_string in ast.walk(tree)
        if isinstance(f_string, ast.JoinedStr)
        for node in ast.walk(f_string)
        if _is_tr_call(node)
    }
    return [
        f"{path}:{line}:{column + 1}: {call} is inside an f-string, where "
        "pyside6-lupdate can miss it; move the call out of the f-string"
        for (line, column), call in sorted(calls.items())
    ]


def _run_qt_tool(source: Path, name: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the PySide6 tool ``name`` with ``args`` for the check of ``source``.

    Raise ``_CheckEnded`` when the tool is not installed or cannot be started.
    """
    try:
        return subprocess.run([_qt_tool(name), *args], capture_output=True, text=True)
    except OSError as error:  # FileNotFoundError from _qt_tool, or a failed start
        raise _CheckEnded(f"{source}: cannot run {name}: {error}") from error


def _updated_copy(source: Path, root: ET.Element, code: list[Path], tmp_dir: Path) -> Path:
    """Run ``pyside6-lupdate`` on a copy of ``source`` (whose parsed root is ``root``).

    Return the copy. No ``-no-obsolete``: a message whose text left the code stays, marked
    ``vanished``, and a text missing from the file is added as ``unfinished``. Raise
    ``_CheckEnded`` when the copy cannot be made or ``pyside6-lupdate`` cannot run, and
    ``_CheckError`` when ``pyside6-lupdate`` fails.
    """
    language = root.get("language", "")
    source_language = root.get("sourcelanguage", _DEFAULT_SOURCE_LANGUAGE)
    updated = tmp_dir / source.name
    try:
        shutil.copyfile(source, updated)
    except OSError as error:
        reason = error.strerror or error
        raise _CheckEnded(f"{source}: cannot be copied to {updated}: {reason}") from error
    args = [str(path) for path in code]
    args += ["-source-language", source_language, "-locations", "none"]
    if language:
        args += ["-target-language", language]
    result = _run_qt_tool(source, "pyside6-lupdate", [*args, "-ts", str(updated)])
    if result.returncode != 0:
        output = (result.stderr or result.stdout).strip()
        raise _CheckError(f"{source}: pyside6-lupdate failed: {output}")
    return updated


def check_file(source: Path, code: list[Path], tmp_dir: Path) -> list[str]:
    """Return one message per problem of one ``.ts`` file (empty when it is complete).

    A ``.ts`` file that cannot be read ends its check with one message. A failure of
    ``pyside6-lupdate`` is one more problem: the ones found before it are kept and
    ``pyside6-lrelease`` still runs. A Qt tool that is missing or cannot be started, or a
    copy of the file that cannot be made, ends the check with one more problem (the ones
    found before it are kept).
    """
    try:
        return _check_file(source, code, tmp_dir)
    except _CheckError as error:
        return [str(error)]


def _is_blank(translation: ET.Element) -> bool:
    """Return whether a translation, or any of its plural forms or length variants, is blank.

    Blank means empty or only whitespace. A plural message (``numerus="yes"``) keeps its texts in
    ``<numerusform>`` children and a message with length variants in ``<lengthvariant>``
    children; the ``<translation>`` element's own text is then only the indentation.
    """
    forms = translation.findall("numerusform") or [translation]
    texts = [
        variant.text for form in forms for variant in (form.findall("lengthvariant") or [form])
    ]
    return any(not (text or "").strip() for text in texts)


def _check_file(source: Path, code: list[Path], tmp_dir: Path) -> list[str]:
    problems: list[str] = []
    root = _parse(source)
    messages = _messages(root)
    for message in messages:
        kind = message.translation.get("type")
        if message.is_gone:
            problems.append(f"{source}: {message} is no longer in the code ({kind})")
        elif kind is not None:
            problems.append(f"{source}: {message} is not finished ({kind})")
        elif _is_blank(message.translation):
            problems.append(f"{source}: {message} has an empty translation")
    if code:
        try:
            problems += _compare_with_code(source, root, code, tmp_dir, messages)
        except _CheckEnded as error:
            return [*problems, str(error)]
        except _CheckError as error:
            # The .ts file itself was read above; keep its problems and still run lrelease.
            problems.append(str(error))
    built = tmp_dir / source.with_suffix(".qm").name
    try:
        result = _run_qt_tool(source, "pyside6-lrelease", [str(source), "-qm", str(built)])
    except _CheckEnded as error:
        return [*problems, str(error)]
    if result.returncode != 0 or not built.exists():
        problems.append(f"{source}: pyside6-lrelease failed: {result.stderr.strip()}")
    return problems


def _compare_with_code(
    source: Path,
    root: ET.Element,
    code: list[Path],
    tmp_dir: Path,
    messages: list[_Message],
) -> list[str]:
    """Return the ``tr()`` texts that differ between the code and ``source``.

    ``messages`` are the messages of ``source``. The copy updated by ``pyside6-lupdate`` says
    what the code needs: which messages, which of them are plurals and with how many forms.
    Raise ``_CheckError`` when ``pyside6-lupdate`` fails or writes a file that is not XML.
    """
    problems: list[str] = []
    updated = _updated_copy(source, root, code, tmp_dir)
    updated_root = _parse(updated, reported_as=f"{source}: the file written by pyside6-lupdate")
    known: dict[tuple[str, str, str], list[_Message]] = {}
    for message in messages:
        known.setdefault(message.key, []).append(message)
    for needed in _messages(updated_root):
        if needed.key not in known:
            problems.append(f"{source}: {needed} is in the code but not in the file")
            continue
        # The caller reports the messages that are marked as gone in the file.
        present = [message for message in known[needed.key] if not message.is_gone]
        if needed.is_gone:
            if present:
                problems.append(f"{source}: {needed} is no longer in the code")
            continue
        for message in present:
            if needed.is_plural and not message.is_plural:
                problems.append(
                    f"{source}: {message} is not a plural in the file, "
                    "but pyside6-lupdate reads a plural in the code"
                )
            elif message.is_plural and not needed.is_plural:
                problems.append(
                    f"{source}: {message} is a plural in the file, "
                    "but pyside6-lupdate does not read a plural in the code"
                )
            elif message.form_count < needed.form_count:
                problems.append(
                    f"{source}: {message} has {message.form_count} plural form(s), "
                    f"the language needs {needed.form_count}"
                )
    return problems


def check_directory(i18n_dir: Path) -> list[str]:
    """Return one message per problem found in ``i18n_dir`` (empty when all is complete)."""
    sources = sorted(i18n_dir.glob("*.ts"))
    if not sources:
        return [f"{i18n_dir}: no .ts files"]
    code = _code_sources(i18n_dir)
    problems: list[str] = []
    if not code:
        problems.append(
            f"{i18n_dir.parent}: no *.py files, so the tr() texts of the code were not compared"
        )
    for path in code:
        problems += _tr_in_f_strings(path)
    with tempfile.TemporaryDirectory() as tmp:
        for source in sources:
            problems += check_file(source, code, Path(tmp))
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dirs = [Path(arg) for arg in args] or list(DEFAULT_I18N_DIRS)
    problems = [problem for directory in dirs for problem in check_directory(directory)]
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        print(
            "Fix the code where a line above names a .py file. Then update the .ts files with "
            "pyside6-lupdate and translate every entry "
            "(see mrfoundry.app.languages).",
            file=sys.stderr,
        )
        return 1
    print(f"OK: the .ts files in {len(dirs)} directory(ies) are complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
