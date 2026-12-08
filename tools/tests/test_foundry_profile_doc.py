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
_SHORT_CITE = re.compile(r"`(\w+)` \(`:(\d+)")
_CITE = re.compile(r"`([\w.]+)`(?: \(|, |; )`(\w+\.py):(\d+)`")


def test_doc_cites_point_at_the_named_code(doc_text: str) -> None:
    """Each ``name``, ``file.py:N`` cite lands on a line that names it (line numbers go stale)."""
    cites = _CITE.findall(doc_text)
    # "Entry specifics (all in `profile.py`)": `Parameter` (`:553`) and the like
    cites += [(name, "profile.py", line) for name, line in _SHORT_CITE.findall(doc_text)]
    assert len(cites) > 20
    stale = []
    for name, file, line in cites:
        text = (_CODE_DIR / file).read_text(encoding="utf-8").splitlines()[int(line) - 1]
        if name.rsplit(".", 1)[-1] not in text:
            stale.append(f"{name} at {file}:{line}")
    assert not stale, "stale cites in docs/foundry-profile.md: " + ", ".join(stale)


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
