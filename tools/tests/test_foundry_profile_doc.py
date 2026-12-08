"""Keep ``docs/foundry-profile.md`` in step with ``mrfoundry.core.profile``."""

import re
from pathlib import Path

import pytest

from mrfoundry.core.materials import CONFIDENCE_CEILINGS, REQUIRED_METADATA, Origin
from mrfoundry.core.profile import APPLIES_TO_KEYS, PROFILE_ORIGINS, SECTIONS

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


def test_doc_origin_split_matches_code() -> None:
    profile = {o.value for o in PROFILE_ORIGINS}
    assert {o.value for o in Origin} - profile == {"lab_measurement", "calphad"}


@pytest.mark.parametrize("key", APPLIES_TO_KEYS)
def test_doc_lists_every_applies_to_key(key: str, doc_text: str) -> None:
    assert f"`{key}`" in doc_text


def _metadata_rows(doc_text: str) -> dict[str, tuple[str, str]]:
    """The rows of the origin metadata table: origin -> (required metadata, ceiling)."""
    table = doc_text.split("| Origin | Required metadata |", 1)[1].split("\n\n", 1)[0]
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
