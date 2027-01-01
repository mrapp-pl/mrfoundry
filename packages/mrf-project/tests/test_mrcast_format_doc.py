"""Keep ``docs/mrcast-format.md`` in step with the project models and the code it cites."""

import ast
import dataclasses
import inspect
import re
from pathlib import Path

import pytest
from pydantic import BaseModel

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CasterRemark,
    CastingModelRef,
    FeedingZonesRecord,
    HotSpotRecord,
    LoadedProject,
    ModulusRecord,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
    ProvenanceStep,
    ZoneConnectionRecord,
    errors,
    load_project,
    save_project,
)
from mrfoundry.project.models import _MAX_GRID_NESTING

REPO = Path(__file__).resolve().parents[3]
DOC = REPO / "docs" / "mrcast-format.md"
MODELS: list[type[BaseModel]] = [
    Project,
    CasterRemark,
    CastingModelRef,
    MoldOrientation,
    PartingPlane,
    AnalysisRecord,
    AnalysisInputRef,
    AnalysisWarning,
    ModulusRecord,
    FeedingZonesRecord,
    HotSpotRecord,
    ZoneConnectionRecord,
    Provenance,
    ProvenanceStep,
]


@pytest.fixture(scope="module")
def doc_text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_doc_mentions_current_schema_version(doc_text: str) -> None:
    assert f"schema version {CURRENT_SCHEMA_VERSION}" in doc_text


def test_doc_states_the_grid_nesting_limit(doc_text: str) -> None:
    (line,) = [line for line in doc_text.splitlines() if "`_MAX_GRID_NESTING`" in line]
    assert f" {_MAX_GRID_NESTING}" in line


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__name__)
def test_doc_lists_every_model_and_field(model: type[BaseModel], doc_text: str) -> None:
    assert f"`{model.__name__}`" in doc_text
    missing = [name for name in model.model_fields if f"`{name}`" not in doc_text]
    assert not missing, f"{model.__name__} fields missing from {DOC.name}: {missing}"


def test_doc_lists_every_loaded_project_field(doc_text: str) -> None:
    """``LoadedProject`` is a dataclass, not a model, so the test above does not cover it.

    The fields are looked up in the paragraph that describes the result of
    ``load_project``, so a common name such as ``files`` elsewhere does not count.
    """
    paragraphs = [part for part in doc_text.split("\n\n") if "a `LoadedProject` with" in part]
    assert len(paragraphs) == 1, f"no single LoadedProject paragraph in {DOC.name}"
    names = [field.name for field in dataclasses.fields(LoadedProject)]
    assert "stored_schema_version" in names
    missing = [name for name in names if f"`{name}`" not in paragraphs[0]]
    assert not missing, f"LoadedProject fields missing from {DOC.name}: {missing}"


# A code cite names a module and the symbols in it: "(`mrfoundry.workflow.model_import`:
# `_safe_file_name`, `create_project_from_import`)". `Class.attribute` names a class member.
_SYMBOL_CITE = re.compile(r"`(?P<module>mrfoundry(?:\.\w+)+)`: (?P<names>`[\w.]+`(?:, `[\w.]+`)*)")
# Line numbers go stale with every change of the cited file, so the page uses none.
_LINE_CITE = re.compile(r"\.py`?:\d|\blines? \d|#?\bL\d", re.IGNORECASE)


def _module_file(module: str) -> Path | None:
    """The source file of ``module`` in one of the workspace packages, or ``None``."""
    relative = Path("src", *module.split(".")).with_suffix(".py")
    found = [
        path for path in (REPO / "packages").glob("*/" + relative.as_posix()) if path.is_file()
    ]
    return found[0] if len(found) == 1 else None


def _defined_names(body: list[ast.stmt]) -> set[str]:
    """Names that the statements of ``body`` define: functions, classes and assignments."""
    names: set[str] = set()
    for node in body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _has_symbol(tree: ast.Module, name: str) -> bool:
    """Whether ``tree`` defines ``name`` at module level, or ``Class.member`` in a class."""
    owner, _, member = name.rpartition(".")
    if not owner:
        return name in _defined_names(tree.body)
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner]
    return any(member in _defined_names(node.body) for node in classes)


def _symbol_cites(doc_text: str) -> list[tuple[str, list[str]]]:
    return [
        (cite["module"], re.findall(r"`([\w.]+)`", cite["names"]))
        for cite in _SYMBOL_CITE.finditer(doc_text)
    ]


def test_doc_cites_code_without_line_numbers(doc_text: str) -> None:
    stale = [line for line in doc_text.splitlines() if _LINE_CITE.search(line)]
    assert not stale, f"line-number cites in {DOC.name}, cite a symbol instead: {stale}"


def test_doc_cites_symbols_that_exist(doc_text: str) -> None:
    """Every ``(`module`: `symbol`, ...)`` cite names a module that defines each symbol."""
    cites = _symbol_cites(doc_text)
    # A cite in another form would be skipped silently; section 1.1 has 16.
    assert len(cites) >= 16, f"found {len(cites)} cites; lower the count if one was removed"
    problems: list[str] = []
    for module, names in cites:
        path = _module_file(module)
        if path is None:
            problems.append(f"no single source file for {module}")
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        problems.extend(f"{module} has no {name}" for name in names if not _has_symbol(tree, name))
    assert not problems, f"stale cites in {DOC.name}: " + "; ".join(problems)


_ERROR_SECTION = re.compile(r"^## 6\. .*?(?=^## )", re.MULTILINE | re.DOTALL)
# An exception named at the start of a line of a Google-style "Raises:" section.
_RAISES_ENTRY = re.compile(r"^\s+(\w+(?:Error|Exception)):", re.MULTILINE)


@pytest.fixture(scope="module")
def error_section(doc_text: str) -> str:
    match = _ERROR_SECTION.search(doc_text)
    assert match is not None, f"section 6 not found in {DOC.name}"
    return match.group()


def test_error_section_names_every_project_file_error(error_section: str) -> None:
    classes = [
        name
        for name, value in vars(errors).items()
        if inspect.isclass(value)
        and issubclass(value, errors.ProjectFileError)
        and value.__module__ == errors.__name__
    ]
    assert "NewerSchemaVersionError" in classes
    missing = [name for name in classes if f"`{name}`" not in error_section]
    assert not missing, f"section 6 of {DOC.name} does not name {missing}"


@pytest.mark.parametrize("function", [load_project, save_project], ids=lambda f: f.__name__)
def test_error_section_names_every_documented_exception(
    function: object, error_section: str
) -> None:
    """Each exception in the ``Raises:`` section of the docstring is named in section 6."""
    docstring = inspect.getdoc(function) or ""
    raises = docstring.partition("Raises:")[2]
    names = _RAISES_ENTRY.findall(raises)
    assert len(names) >= 6, f"found only {names} in the docstring; did its format change?"
    missing = [name for name in names if f"`{name}`" not in error_section]
    assert not missing, f"section 6 of {DOC.name} does not name {missing}"


def test_error_section_names_every_public_function_of_archive(error_section: str) -> None:
    path = _module_file("mrfoundry.project.archive")
    assert path is not None
    tree = ast.parse(path.read_text(encoding="utf-8"))
    functions = [
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    ]
    assert "load_project_bytes" in functions
    missing = [name for name in functions if f"`{name}`" not in error_section]
    assert not missing, f"section 6 of {DOC.name} does not name {missing}"


def test_error_section_names_the_size_attributes(error_section: str) -> None:
    """Section 6 names the keyword arguments that ``ArchiveTooLargeError`` keeps."""
    parameters = inspect.signature(errors.ArchiveTooLargeError).parameters
    attributes = [
        name for name, value in parameters.items() if value.kind is inspect.Parameter.KEYWORD_ONLY
    ]
    assert attributes == ["size_bytes", "limit_bytes"]
    missing = [name for name in attributes if f"`{name}`" not in error_section]
    assert not missing, f"section 6 of {DOC.name} does not name {missing}"
