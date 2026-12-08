"""Keep ``docs/foundry-profile.md`` in step with ``mrfoundry.core.profile``."""

from pathlib import Path

import pytest

from mrfoundry.core.materials import Origin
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
