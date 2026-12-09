"""The code cites of ``docs/user/workflow-steps.md`` must name code that exists.

The page "Where each row is in the code" cites code as ``path.py::name``: a function, a
class, a method (``Class.method``) or a field (``Class.field``) defined in that file. Cites
carry no line numbers, because lines move with every change to a file that many PRs touch
(``cli.py``, ``main_window.py``, ``html.py``). The test parses each cited file with
:mod:`ast` and fails when

- a cited file does not exist or a cited name is not defined in it (rename the cite);
- the doc has a line number after a ``.py`` path, in backticks or not (cite the symbol);
- the doc has a backticked ``.py`` path or ``::`` cite that the cite pattern does not read;
- the cite pattern no longer finds the doc's cites.

Only names defined directly in the module or class body count: a name defined inside a
module-level ``if`` or ``try`` block, or an attribute set in ``__init__``, is reported as
missing, so pick another cite for it.

``app/`` in a cite is short for ``packages/mrf-app/src/mrfoundry/app/``, as the page says.
"""

from __future__ import annotations

import ast
import re
import sys
from functools import cache
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DOC = REPO / "docs/user/workflow-steps.md"
APP_PREFIX = "app/"
APP_DIR = "packages/mrf-app/src/mrfoundry/app/"
MIN_CITES = 30  # the page has 32 distinct symbol cites; fewer means the pattern broke

# A relative .py path as the page writes it.
_PATH = r"(?:app|packages)/[\w/.-]+\.py"
# A symbol cite in backticks: path, "::" and a dotted name.
_CITE = re.compile(rf"`({_PATH})::([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)`")
# A file cite in backticks (a module docstring, for example).
_FILE = re.compile(rf"`({_PATH})`")
# A backticked span with a line number, ":N" or ":N-M": the page must not have any.
_LINE_CITE = re.compile(r"`[^`\s]+:\d+(?:-\d+)?`")
# A line number after a .py path anywhere in the text, also outside backticks and in links
# ("cli.py:198", "cli.py#L198", "cli.py` line 198").
_LINE_AFTER_PATH = re.compile(r"\.py`?(?::\d|#L\d|\s+lines?\s+\d)")
# Any backticked span that names a .py file or holds "::", spaces included: each must be a
# _CITE or a _FILE.
_ANY_CODE_REF = re.compile(r"`[^`\n]*(?:\.py\b|::)[^`\n]*`")

_Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _doc_text() -> str:
    return DOC.read_text(encoding="utf-8")


def _doc_cites() -> list[tuple[str, str]]:
    """Every symbol cite of the doc as (path, dotted name), in order, without repeats."""
    return list(dict.fromkeys((m.group(1), m.group(2)) for m in _CITE.finditer(_doc_text())))


def _doc_files() -> list[str]:
    """Every ``.py`` path the doc cites, with or without a symbol, without repeats."""
    text = _doc_text()
    paths = [m.group(1) for m in _CITE.finditer(text)] + _FILE.findall(text)
    return list(dict.fromkeys(paths))


def _repo_path(path: str) -> Path:
    if path.startswith(APP_PREFIX):
        path = APP_DIR + path.removeprefix(APP_PREFIX)
    return REPO / path


def _names(body: list[ast.stmt]) -> dict[str, ast.AST]:
    """The names a module or class body defines: defs, classes and assigned names."""
    names: dict[str, ast.AST] = {}
    for node in body:
        if isinstance(node, _Definition):
            names[node.name] = node
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names[node.target.id] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = node
    return names


@cache
def _module(path: str) -> ast.Module:
    return ast.parse(_repo_path(path).read_text(encoding="utf-8"), filename=path)


def _defines(path: str, name: str) -> bool:
    """Whether ``name`` (``a`` or ``A.b``) is defined at module level of ``path``."""
    body: list[ast.stmt] = _module(path).body
    *outer, last = name.split(".")
    for part in outer:
        node = _names(body).get(part)
        if not isinstance(node, ast.ClassDef):
            return False
        body = node.body
    return last in _names(body)


def test_the_doc_has_cites() -> None:
    assert len(_doc_cites()) >= MIN_CITES, "the cite pattern no longer matches the doc"


def test_the_doc_has_no_line_numbers() -> None:
    text = _doc_text()
    line_cites = sorted(set(_LINE_CITE.findall(text)))
    assert not line_cites, f"cite the symbol as path.py::name, not a line: {line_cites}"
    after_path = sorted({text[m.start() - 30 : m.end()] for m in _LINE_AFTER_PATH.finditer(text)})
    assert not after_path, f"cite the symbol as path.py::name, not a line: {after_path}"


@pytest.mark.parametrize(
    "text",
    ["see app/cli.py:198", "[cli](../app/cli.py#L198)", "`app/cli.py` line 198"],
)
def test_line_numbers_outside_backticks_are_found(text: str) -> None:
    assert _LINE_AFTER_PATH.search(text)


def test_a_cite_with_spaces_is_not_read() -> None:
    text = "`app/cli.py :: _import`"
    assert _ANY_CODE_REF.findall(text) == [text]
    assert not _CITE.findall(text)


def test_every_code_reference_is_read() -> None:
    text = _doc_text()
    read = {m.group(0) for m in _CITE.finditer(text)} | {m.group(0) for m in _FILE.finditer(text)}
    unread = sorted(set(_ANY_CODE_REF.findall(text)) - read)
    assert not unread, f"code references the test does not read (extend _CITE): {unread}"


@pytest.mark.parametrize("path", _doc_files())
def test_cited_file_exists(path: str) -> None:
    assert _repo_path(path).is_file(), f"{path}: the file does not exist"


@pytest.mark.parametrize(("path", "name"), _doc_cites(), ids=[f"{p}::{n}" for p, n in _doc_cites()])
def test_cited_symbol_is_defined(path: str, name: str) -> None:
    assert _repo_path(path).is_file(), f"{path}: the file does not exist"
    assert _defines(path, name), (
        f"{path}::{name}: no such function, class, method or field. Fix the cite in {DOC.name}."
    )


_FIXTURE = """
LIMIT: int = 3
NAME = "x"


def outer() -> None:
    def inner() -> None:
        pass


class Panel:
    field: int = 1
    other = 2

    def text(self) -> str:
        local = "y"
        return local

    class Inner:
        pass
"""


@pytest.mark.parametrize(
    ("name", "defined"),
    [
        ("LIMIT", True),
        ("NAME", True),
        ("outer", True),
        ("Panel", True),
        ("Panel.field", True),
        ("Panel.other", True),
        ("Panel.text", True),
        ("Panel.Inner", True),
        ("missing", False),
        ("outer.inner", False),  # a nested function is not a cite target
        ("Panel.text.local", False),  # nor is a local variable
        ("Panel.missing", False),
        ("Panel.field.real", False),
        ("LIMIT.real", False),
    ],
)
def test_defines_reads_module_and_class_names(
    monkeypatch: pytest.MonkeyPatch, name: str, defined: bool
) -> None:
    monkeypatch.setattr(sys.modules[__name__], "_module", lambda _path: ast.parse(_FIXTURE))
    assert _defines("fixture.py", name) is defined
