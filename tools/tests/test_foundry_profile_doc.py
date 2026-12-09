"""Keep ``docs/foundry-profile.md`` in step with ``mrfoundry.core.profile``."""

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
# Every code cite in the page: `file.py:N`, `file.py:N-M`, or `:N` / `:N-M` for profile.py.
_ANY_CITE = re.compile(r"`(?P<file>\w+\.py)?:(?P<first>\d+)(?:-(?P<last>\d+))?`")
# The names a cite points at, right before it: "`A`, `B` and `C` (" or "`A`, " or "`A` in ".
_NAMES_BEFORE = re.compile(r"((?:`[\w.]+`(?:, | and ))*`[\w.]+`)(?: \(|, |; | in )$")
_DOCSTRING_BEFORE = "module docstring, "  # compared in lower case
# "Records (`:679-912`): `ladle`, `basin`, ...": the record kinds follow the cite.
_RECORDS_BEFORE = "Records ("


def _check_cite(line: str, cite: re.Match[str]) -> str | None:
    """Why ``cite`` in ``line`` is stale or unchecked, or ``None`` if it points at its names."""
    file = cite["file"] or "profile.py"  # "Entry specifics (all in `profile.py`)"
    first = int(cite["first"])
    last = int(cite["last"] or first)
    code = (_CODE_DIR / file).read_text(encoding="utf-8").splitlines()
    where = f"{file}:{cite['first']}" + (f"-{cite['last']}" if cite["last"] else "")
    if not 1 <= first <= last <= len(code):
        return f"{where} is not a line range of the file"
    span = "\n".join(code[first - 1 : last])
    before = line[: cite.start()]
    if before.lower().endswith(_DOCSTRING_BEFORE):
        closing = [n for n in range(first + 1, last + 1) if '"""' in code[n - 1]]
        if first != 1 or not code[0].startswith('"""') or closing != [last]:
            return f"{where} is not the module docstring"
        return None
    if before.endswith(_RECORDS_BEFORE):
        kinds = re.findall(r"`(\w+)`", line[cite.end() :])
        missing = [kind for kind in kinds if f'Literal["{kind}"]' not in span]
        return f"record kinds {missing} not in {where}" if not kinds or missing else None
    names_before = _NAMES_BEFORE.search(before)
    if names_before is None:
        return f"{where} has no name the test can check"
    names = re.findall(r"`([\w.]+)`", names_before[1])
    words = [name.rsplit(".", 1)[-1] for name in names]
    missing = [name for name, word in zip(names, words, strict=True) if not _has_word(span, word)]
    if missing:
        return f"{missing} not at {where}"
    if last > first and not _has_word(code[first - 1], words[0]):
        return f"{where} does not start at {names[0]}"
    return None


def _has_word(text: str, word: str) -> bool:
    """``word`` as a whole identifier, so ``parameter`` does not match ``parameter_id``."""
    return re.search(rf"(?<![\w]){re.escape(word)}(?![\w])", text) is not None


def _cites(doc_text: str) -> list[tuple[str, re.Match[str]]]:
    return [(line, cite) for line in doc_text.splitlines() for cite in _ANY_CITE.finditer(line)]


def test_doc_cites_point_at_the_named_code(doc_text: str) -> None:
    """Every ``file.py:N`` cite in the page lands on the code it names (line numbers go stale).

    A single line must contain the name as a whole word; a range must exist, contain every
    name and start at the line of the first name.
    """
    cites = _cites(doc_text)
    assert len(cites) >= 40
    # A cite in another form ("`core/profile.py:1`", "`profile.py`:1") would be skipped silently.
    assert len(cites) == len(re.findall(r"\.py`?:\d|`:\d", doc_text))
    problems = [problem for line, cite in cites if (problem := _check_cite(line, cite))]
    assert not problems, "stale or unchecked cites in docs/foundry-profile.md: " + "; ".join(
        problems
    )


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("`load_profile` (`profile.py:1`)", "['load_profile'] not at profile.py:1"),
        ("`Origin` in `materials.py:1`", "['Origin'] not at materials.py:1"),
        (
            "`MANIFEST_FILE`, `REFS_FILE` and `Origin` (`profile.py:152-154`)",
            "['Origin'] not at profile.py:152-154",
        ),
        ("`SECTIONS` (`profile.py:999999`)", "profile.py:999999 is not a line range of the file"),
        ("`SECTIONS` (`profile.py:5-2`)", "profile.py:5-2 is not a line range of the file"),
        ("Module docstring, `profile.py:1-5`", "profile.py:1-5 is not the module docstring"),
        ("Records (`:1-2`): `ladle`", "record kinds ['ladle'] not in profile.py:1-2"),
        ("the class is at `profile.py:1`", "profile.py:1 has no name the test can check"),
        ("`SECTIONS` (`profile.py:1-999`)", "profile.py:1-999 does not start at SECTIONS"),
        ("`is_dr` (`profile.py:1-999`)", "['is_dr'] not at profile.py:1-999"),
    ],
)
def test_cite_check_catches_bad_cites(line: str, problem: str) -> None:
    ((_, cite),) = _cites(line)
    assert _check_cite(line, cite) == problem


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
