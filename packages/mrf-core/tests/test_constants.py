"""Tests for mrfoundry.core.constants and mrfoundry.core.bibtex.

All TOML and BibTeX files are fixtures written to ``tmp_path``. Their values and keys are
made up for the tests and are not real constants or references.
"""

from pathlib import Path

import pytest

from mrfoundry.core.bibtex import load_bibtex_keys, parse_bibtex_keys
from mrfoundry.core.constants import (
    TODO_SOURCE,
    Confidence,
    ConstantsLoadError,
    SourceRef,
    load_constants,
    load_constants_file,
)
from mrfoundry.core.validity import WarningCode

GOOD_ENTRY = """
[[constants]]
id = "fixture_length_m"
value = 0.5
unit = "m"
description = "Test fixture, not a real constant."
confidence = "medium"
source = { bibtex_key = "Fixture2000", page = "12" }
valid_range = { min = 0.0, max = 1.0, unit = "m" }
"""

TODO_ENTRY = """
[[constants]]
id = "fixture_density_kg_per_m3"
value = 3.0
unit = "kg/m3"
description = "Test fixture without a source yet."
confidence = "low"
source = "TODO(source)"
valid_range = { min = 1.0, max = 5.0, unit = "kg/m3" }
"""


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def entry(**overrides: str) -> str:
    """Return GOOD_ENTRY with whole lines replaced: overrides map a key to its new line."""
    lines = []
    for line in GOOD_ENTRY.strip().splitlines():
        key = line.split("=", 1)[0].strip()
        if key in overrides:
            if overrides[key]:
                lines.append(overrides[key])
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


def test_load_good_file(tmp_path: Path) -> None:
    (constant,) = load_constants_file(write(tmp_path, "a.toml", GOOD_ENTRY))
    assert constant.id == "fixture_length_m"
    assert constant.value == 0.5
    assert constant.unit == "m"
    assert constant.confidence is Confidence.MEDIUM
    assert constant.source == SourceRef(bibtex_key="Fixture2000", page="12")
    assert constant.valid_range.max == 1.0
    assert not constant.needs_source
    assert constant.source_keys == ("Fixture2000",)
    result = constant.as_result()
    assert result.value == 0.5
    assert result.unit == "m"
    assert result.source_keys == ("Fixture2000",)
    assert not result.has_warnings


def test_integer_page_and_value_are_accepted(tmp_path: Path) -> None:
    text = entry(
        value="value = 1",
        source='source = { bibtex_key = "Fixture2000", page = 7 }',
    )
    (constant,) = load_constants_file(write(tmp_path, "a.toml", text))
    assert constant.value == 1.0
    assert isinstance(constant.source, SourceRef)
    assert constant.source.page == "7"


def test_todo_source_loads_but_is_flagged(tmp_path: Path) -> None:
    (constant,) = load_constants_file(write(tmp_path, "a.toml", TODO_ENTRY))
    assert constant.source == TODO_SOURCE
    assert constant.needs_source
    assert constant.source_keys == ()
    result = constant.as_result()
    assert result.value == 3.0
    assert [warning.code for warning in result.warnings] == [WarningCode.MISSING_SOURCE]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source": ""}, "source"),
        ({"valid_range": ""}, "valid_range"),
        ({"description": ""}, "description"),
        ({"confidence": ""}, "confidence"),
        ({"unit": ""}, "unit"),
        ({"source": 'source = { bibtex_key = "Fixture2000" }'}, "page"),
        ({"source": 'source = { bibtex_key = "Fixture2000", page = "" }'}, "page"),
        ({"source": 'source = { bibtex_key = "Fixture2000", page = "  " }'}, "page"),
        ({"source": 'source = { page = "12" }'}, "bibtex_key"),
        ({"source": 'source = { bibtex_key = "TODO(source)", page = "12" }'}, "bibtex_key"),
        ({"source": 'source = "unknown"'}, "source"),
        ({"unit": 'unit = "mm"'}, "not an SI unit"),
        ({"unit": 'unit = "s"'}, "differs from unit"),
        ({"valid_range": 'valid_range = { min = 0.0, max = 1.0, unit = "mm" }'}, "SI unit"),
        ({"valid_range": 'valid_range = { min = 0.0, max = 0.1, unit = "m" }'}, "outside"),
        ({"valid_range": 'valid_range = { min = 1.0, max = 0.0, unit = "m" }'}, "greater"),
        ({"valid_range": 'valid_range = { min = 0.0, unit = "m" }'}, "max"),
        ({"value": 'value = "0.5"'}, "number"),
        ({"value": "value = true"}, "number"),
        ({"value": "value = nan"}, "finite"),
        ({"confidence": 'confidence = "certain"'}, "confidence"),
        ({"id": 'id = "Bad-Id"'}, "id"),
        ({"description": 'description = " "'}, "description"),
        ({"description": 'description = "ok"\nnotes = "extra"'}, "notes"),
    ],
)
def test_bad_entries_are_rejected(tmp_path: Path, overrides: dict[str, str], message: str) -> None:
    path = write(tmp_path, "bad.toml", entry(**overrides))
    with pytest.raises(ConstantsLoadError, match=message) as info:
        load_constants_file(path)
    assert info.value.path == path


def test_invalid_toml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConstantsLoadError, match="invalid TOML"):
        load_constants_file(write(tmp_path, "bad.toml", "[[constants]\nid = 1"))


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConstantsLoadError, match="cannot read"):
        load_constants_file(tmp_path / "missing.toml")


@pytest.mark.parametrize("text", ["", "constants = []\n", 'title = "x"\n' + GOOD_ENTRY])
def test_empty_or_unknown_top_level_is_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConstantsLoadError):
        load_constants_file(write(tmp_path, "bad.toml", text))


def test_duplicate_id_in_one_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConstantsLoadError, match="duplicate"):
        load_constants_file(write(tmp_path, "a.toml", GOOD_ENTRY + GOOD_ENTRY))


def test_load_directory(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", GOOD_ENTRY)
    write(tmp_path, "b.toml", TODO_ENTRY)
    write(tmp_path, "README.md", "not a constants file")
    registry = load_constants(tmp_path)
    assert len(registry) == 2
    assert list(registry) == ["fixture_length_m", "fixture_density_kg_per_m3"]
    assert registry["fixture_length_m"].value == 0.5
    assert registry.origin("fixture_density_kg_per_m3") == tmp_path / "b.toml"
    assert [constant.id for constant in registry.needing_source()] == ["fixture_density_kg_per_m3"]
    with pytest.raises(KeyError):
        registry["missing"]


def test_duplicate_id_across_files_is_rejected(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", GOOD_ENTRY)
    write(tmp_path, "b.toml", GOOD_ENTRY)
    with pytest.raises(ConstantsLoadError, match="already defined"):
        load_constants(tmp_path)


def test_missing_directory_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConstantsLoadError, match="does not exist"):
        load_constants(tmp_path / "missing")


def test_empty_directory_loads_nothing(tmp_path: Path) -> None:
    assert len(load_constants(tmp_path)) == 0


def test_parse_bibtex_keys() -> None:
    text = """
% @book{Commented2000, title={no}}
@book{Alpha2001,
  title = {A},
}
@Article ( Beta-2002:x ,
  title = {B})
@comment{Gamma2003, ignored}
@string{journal = "J"}
"""
    assert parse_bibtex_keys(text) == frozenset({"Alpha2001", "Beta-2002:x"})


def test_load_bibtex_keys(tmp_path: Path) -> None:
    path = write(tmp_path, "refs.bib", "% header only\n")
    assert load_bibtex_keys(path) == frozenset()


def test_repository_refs_bib_parses() -> None:
    refs = Path(__file__).resolve().parents[3] / "docs" / "theory" / "refs.bib"
    assert isinstance(load_bibtex_keys(refs), frozenset)


def test_constants_fingerprint_none_without_toml_files(tmp_path: Path) -> None:
    from mrfoundry.core.constants import constants_fingerprint

    (tmp_path / "README.md").write_text("x")
    assert constants_fingerprint(tmp_path) is None


def test_constants_fingerprint_changes_with_content_and_ignores_line_endings(
    tmp_path: Path,
) -> None:
    from mrfoundry.core.constants import constants_fingerprint

    file = tmp_path / "a.toml"
    file.write_bytes(b"x = 1\n")
    lf = constants_fingerprint(tmp_path)
    file.write_bytes(b"x = 1\r\n")
    assert constants_fingerprint(tmp_path) == lf
    file.write_bytes(b"x = 2\n")
    changed = constants_fingerprint(tmp_path)
    assert lf is not None
    assert changed is not None
    assert changed.sha256 != lf.sha256
    assert changed.file_names == ("a.toml",)


def test_constants_fingerprint_missing_directory(tmp_path: Path) -> None:
    from mrfoundry.core.constants import ConstantsLoadError, constants_fingerprint

    with pytest.raises(ConstantsLoadError):
        constants_fingerprint(tmp_path / "nope")


def test_constants_fingerprint_matches_suffix_case_sensitively(tmp_path: Path) -> None:
    from mrfoundry.core.constants import constants_fingerprint

    (tmp_path / "A.TOML").write_text("# upper\n")
    assert constants_fingerprint(tmp_path) is None
    (tmp_path / "b.toml").write_text("# lower\n")
    fingerprint = constants_fingerprint(tmp_path)
    assert fingerprint is not None
    assert fingerprint.file_names == ("b.toml",)
