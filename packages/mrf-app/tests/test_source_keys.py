"""Source keys against the bibliography: fixtures only, no real literature key."""

import sys
from pathlib import Path

import pytest

from mrfoundry.app import source_keys
from mrfoundry.app.source_keys import (
    REFS_BIB_RELATIVE_PATH,
    load_known_keys,
    refs_bib_path,
    source_key_status,
)

_TEST_KEY = "test_key_a"  # a made-up key used only by these tests, not a reference
_KNOWN = frozenset({_TEST_KEY, "test_key_b"})


def test_known_keys_are_ok() -> None:
    assert source_key_status([_TEST_KEY], _KNOWN) == "ok"
    assert source_key_status([_TEST_KEY, "test_key_b"], _KNOWN) == "ok"


def test_unknown_key_is_reported_unknown() -> None:
    assert source_key_status(["test_key_zzz"], _KNOWN) == "unknown"
    assert source_key_status([_TEST_KEY, "test_key_zzz"], _KNOWN) == "unknown"


def test_no_usable_key_is_missing() -> None:
    assert source_key_status([], _KNOWN) == "missing"
    assert source_key_status(["", "  "], _KNOWN) == "missing"
    assert source_key_status(["TODO(source)"], _KNOWN) == "missing"
    assert source_key_status(["TODO", "unknown", "?"], _KNOWN) == "missing"
    assert source_key_status(["has space"], _KNOWN) == "missing"


def test_empty_bibliography_makes_every_key_unknown() -> None:
    assert source_key_status([_TEST_KEY], frozenset()) == "unknown"
    assert source_key_status([], frozenset()) == "missing"


def test_load_known_keys_from_a_fixture_file(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text("% test fixture\n@book{test_key_a,\n  title = {Test}\n}\n", encoding="utf-8")
    keys = load_known_keys(bib)
    assert keys == {_TEST_KEY}
    assert source_key_status([_TEST_KEY], keys) == "ok"


def test_empty_bib_file_gives_no_keys_and_no_error(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text("% comments only\n", encoding="utf-8")
    keys = load_known_keys(bib)
    assert keys == frozenset()
    assert source_key_status([_TEST_KEY], keys) == "unknown"


def test_repository_refs_bib_is_found_and_parses() -> None:
    path = refs_bib_path()
    assert path.is_file()
    assert path.parts[-3:] == REFS_BIB_RELATIVE_PATH.parts
    # The count is not asserted: it grows as references are added. An empty file is valid.
    assert isinstance(load_known_keys(), frozenset)


def test_bundle_path_uses_the_resource_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert source_keys.refs_bib_path() == tmp_path / REFS_BIB_RELATIVE_PATH
