"""Keep ``docs/foundry-profile.md`` in step with ``mrfoundry.core.profile``."""

import ast
import re
from pathlib import Path

import pytest

from mrfoundry.core.materials import CONFIDENCE_CEILINGS, REQUIRED_METADATA, Origin
from mrfoundry.core.profile import (
    APPLIES_TO_KEYS,
    PROFILE_ORIGINS,
    SECTIONS,
    profile_source_key,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "foundry-profile.md"


@pytest.fixture(scope="module")
def doc_text() -> str:
    return DOC.read_text(encoding="utf-8")


@pytest.mark.parametrize("section", sorted(SECTIONS))
def test_doc_lists_every_section(section: str, doc_text: str) -> None:
    assert f"`{section}`" in doc_text


def test_doc_lists_section_arrays_and_record_kinds(doc_text: str) -> None:
    for rules in SECTIONS.values():
        for name in (*rules.arrays, *rules.record_kinds):
            assert f"`{name}`" in doc_text


@pytest.mark.parametrize("origin", sorted(o.value for o in Origin))
def test_doc_lists_every_origin(origin: str, doc_text: str) -> None:
    assert f"`{origin}`" in doc_text


def test_doc_names_the_material_only_origins(doc_text: str) -> None:
    material_only = sorted(o.value for o in Origin if o not in PROFILE_ORIGINS)
    sentence = next(
        line for line in doc_text.splitlines() if "describe material properties" in line
    )
    named = sorted(re.findall(r"`(\w+)`", sentence.split(" describe ", 1)[0]))
    assert named == material_only


def _table(doc_text: str, header: str) -> str:
    """The rows of the Markdown table that starts with ``header``."""
    return doc_text.split(header, 1)[1].split("\n\n", 1)[0]


def _names(cell: str) -> frozenset[str]:
    return frozenset(re.findall(r"`([\w/]+)`", cell))


def test_doc_sections_table_matches_code(doc_text: str) -> None:
    rows = {}
    for line in _table(doc_text, "| Section | Arrays | Record kinds |").splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = (_names(cells[1]), _names(cells[2]))
    assert rows == {name: (rules.arrays, rules.record_kinds) for name, rules in SECTIONS.items()}


def test_doc_source_key_format_matches_code(doc_text: str) -> None:
    assert (
        f"`{profile_source_key('<id>', 0, '<entry id>')}`".replace("r0", "r<revision>") in doc_text
    )


_CODE_DIR = (
    Path(__file__).resolve().parents[2] / "packages" / "mrf-core" / "src" / "mrfoundry" / "core"
)
# A code cite names a file of mrfoundry.core and, right before it, what it defines there:
# "`A`, `B` and `C` (`file.py`" or "`A`, `file.py`" or "`A` in `file.py`".
_CITE = re.compile(r"`(?P<file>\w+\.py)`")
_NAMES_BEFORE = re.compile(r"((?:`[\w.]+`(?:, | and ))*`[\w.]+`)(?: \(|, |; | in )$")
_DOCSTRING_BEFORE = "module docstring, "  # compared in lower case
# "Records (`Record` in `profile.py`): `ladle`, `basin`, ...": the record kinds follow the cite.
_RECORDS_BEFORE = "Records (`Record` in "
# Mentions of a file as a whole, which point at no name in it.
_WHOLE_FILE_BEFORE = ("/core/profile.py`, ", "(all in ")
# Line numbers go stale with every change of the cited file, so the page uses none (#2346).
_LINE_CITE = re.compile(r"\.py`?:\d|`:\d|\blines? \d|#L\d", re.IGNORECASE)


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


def _defines(tree: ast.Module, name: str) -> bool:
    """Whether ``tree`` defines ``name`` at module level, or ``Class.member`` in a class."""
    owner, _, member = name.rpartition(".")
    if not owner:
        return name in _defined_names(tree.body)
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner]
    return any(member in _defined_names(node.body) for node in classes)


def _check_cite(line: str, cite: re.Match[str]) -> str | None:
    """Why ``cite`` in ``line`` is stale or unchecked, or ``None`` if its file has its names."""
    file = cite["file"]
    path = _CODE_DIR / file
    if not path.is_file():
        return f"{file} is not a file of mrfoundry.core"
    code = path.read_text(encoding="utf-8")
    tree = ast.parse(code)
    before = line[: cite.start()]
    if before.endswith(_WHOLE_FILE_BEFORE):
        return None
    if before.lower().endswith(_DOCSTRING_BEFORE):
        return None if ast.get_docstring(tree) else f"{file} has no module docstring"
    if before.endswith(_RECORDS_BEFORE):
        kinds = re.findall(r"`(\w+)`", line[cite.end() :])
        missing = [kind for kind in kinds if f'Literal["{kind}"]' not in code]
        if not kinds or missing:
            return f"record kinds {missing} not in {file}"
    names_before = _NAMES_BEFORE.search(before)
    if names_before is None:
        return f"{file} has no name the test can check"
    names = re.findall(r"`([\w.]+)`", names_before[1])
    missing = [name for name in names if not _defines(tree, name)]
    return f"{missing} not defined in {file}" if missing else None


def _cites(doc_text: str) -> list[tuple[str, re.Match[str]]]:
    return [(line, cite) for line in doc_text.splitlines() for cite in _CITE.finditer(line)]


def _unchecked_files(doc_text: str) -> list[str]:
    """Mentions of a Python file that are neither a cite nor a path from the repository root."""
    mentions = re.findall(r"`?[\w./-]*\.py\b`?", doc_text)
    return [
        mention
        for mention in mentions
        if not _CITE.fullmatch(mention)
        and not ("/" in mention and (DOC.parents[1] / mention.strip("`")).is_file())
    ]


def test_doc_mentions_files_in_a_form_the_test_checks(doc_text: str) -> None:
    """A cite in another form, such as `` `Preset` (profile.py) ``, would be skipped silently."""
    assert not _unchecked_files(doc_text)


@pytest.mark.parametrize("mention", ["profile.py", "`core/profile.py`", "`tools/no_such_file.py`"])
def test_file_mention_check_catches_other_forms(mention: str) -> None:
    assert _unchecked_files(f"`Preset` ({mention}): `ratio`") == [mention]


def test_doc_cites_code_without_line_numbers(doc_text: str) -> None:
    stale = [line for line in doc_text.splitlines() if _LINE_CITE.search(line)]
    assert not stale, f"line-number cites in {DOC.name}, cite a name instead: {stale}"


def test_doc_cites_names_that_exist(doc_text: str) -> None:
    """Every `` `name`, `file.py` `` cite in the page names something that the file defines."""
    cites = _cites(doc_text)
    assert len(cites) >= 40
    problems = [problem for line, cite in cites if (problem := _check_cite(line, cite))]
    assert not problems, f"stale or unchecked cites in {DOC.name}: " + "; ".join(problems)


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("`load_profil` (`profile.py`)", "['load_profil'] not defined in profile.py"),
        # Imported by profile.py, but defined in materials.py.
        ("`Origin` in `profile.py`", "['Origin'] not defined in profile.py"),
        (
            "`MANIFEST_FILE`, `REFS_FILE` and `Origin` (`profile.py`)",
            "['Origin'] not defined in profile.py",
        ),
        ("(`Manifest.is_draft`, `profile.py`)", "['Manifest.is_draft'] not defined in profile.py"),
        ("(`is_draft`, `profile.py`)", "['is_draft'] not defined in profile.py"),
        ("`SECTIONS` (`no_such_file.py`)", "no_such_file.py is not a file of mrfoundry.core"),
        ("Records (`Record` in `profile.py`): `ladel`", "record kinds ['ladel'] not in profile.py"),
        ("Records (`Record` in `profile.py`): none", "record kinds [] not in profile.py"),
        ("the class is in `profile.py`", "profile.py has no name the test can check"),
    ],
)
def test_cite_check_catches_bad_cites(line: str, problem: str) -> None:
    ((_, cite),) = _cites(line)
    assert _check_cite(line, cite) == problem


@pytest.mark.parametrize(
    "line",
    [
        "`load_profile` (`profile.py:1660`)",
        "`Parameter` (`:598`)",
        "`load_profile` (`profile.py`:1660)",
        "`load_profile` (`profile.py`, line 1660)",
        "[load_profile](../packages/mrf-core/src/mrfoundry/core/profile.py#L1660)",
    ],
)
def test_line_cite_check_catches_line_numbers(line: str) -> None:
    assert _LINE_CITE.search(line)


@pytest.mark.parametrize("key", APPLIES_TO_KEYS)
def test_doc_lists_every_applies_to_key(key: str, doc_text: str) -> None:
    assert f"`{key}`" in doc_text


def _metadata_rows(doc_text: str) -> dict[str, tuple[str, str]]:
    """The rows of the origin metadata table: origin -> (required metadata, ceiling)."""
    table = _table(doc_text, "| Origin | Required metadata |")
    rows: dict[str, tuple[str, str]] = {}
    for match in re.finditer(r"^\| `(\w+)` \| (.+) \| `(\w+)` \|$", table, re.MULTILINE):
        rows[match.group(1)] = (match.group(2), match.group(3))
    return rows


def test_doc_metadata_table_has_exactly_the_profile_origins(doc_text: str) -> None:
    assert set(_metadata_rows(doc_text)) == {o.value for o in PROFILE_ORIGINS}


@pytest.mark.parametrize("value", sorted(o.value for o in Origin if o in PROFILE_ORIGINS))
def test_doc_metadata_matches_code(value: str, doc_text: str) -> None:
    origin = Origin(value)
    metadata, ceiling = _metadata_rows(doc_text)[value]
    names = re.findall(r"`(\w+)`", metadata)
    expected = list(REQUIRED_METADATA[origin])
    if origin is Origin.VENDOR_DOCUMENT:
        expected += ["document_version", "date"]  # one of the two, see missing_metadata
        assert "`document_version` or `date`" in metadata
    assert names == expected
    assert ceiling == CONFIDENCE_CEILINGS[origin].value


def test_doc_names_the_mrf_profile_commands(doc_text: str) -> None:
    """The checker section names the shipped commands, linked to cli.md (issue #511)."""
    checker = doc_text.split("## Checker\n", 1)[1].split("\n## ", 1)[0]
    assert "`mrf profile check`" in checker
    assert "`mrf profile show`" in checker
    assert "(cli.md#mrf-profile)" in checker
    cli_doc = (DOC.parent / "cli.md").read_text(encoding="utf-8")
    assert "\n### `mrf profile`\n" in cli_doc  # the heading behind the anchor


def test_doc_has_no_stale_not_implemented_claims(doc_text: str) -> None:
    """CI runs ``tools/check_profile.py`` and ``mrf profile`` exists (issue #511)."""
    assert "CI does not run" not in doc_text
    assert "`mrf` has no `--profile` option" not in doc_text
