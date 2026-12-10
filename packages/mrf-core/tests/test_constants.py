"""Tests for mrfoundry.core.constants and mrfoundry.core.bibtex.

All TOML and BibTeX files are fixtures written to ``tmp_path``. Their values and keys are
made up for the tests and are not real constants or references.
"""

from pathlib import Path

import pytest

from mrfoundry.core.bibtex import (
    BIBTEX_READ_ERRORS,
    BibtexProblem,
    bibtex_problem_error,
    bibtex_problem_message,
    bibtex_read_error,
    bibtex_read_message,
    load_bibtex,
    load_bibtex_keys,
    parse_bibtex,
    parse_bibtex_keys,
)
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
        # Finding 5 of #247: TOML booleans and strings were coerced to range bounds.
        (
            {"valid_range": 'valid_range = { min = false, max = true, unit = "m" }'},
            "must be a number",
        ),
        (
            {"valid_range": 'valid_range = { min = "0.0", max = "1.0", unit = "m" }'},
            "must be a number",
        ),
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


# The three cases of finding 3 in #247: a key that only looks like an entry. Each file holds
# at most the real entry Real2000.
NOT_TOP_LEVEL_BIBS = {
    "inside_a_comment_block": "@comment{\n@book{Hidden2001,\n title={not a real entry},\n}\n}\n",
    "after_an_inline_percent": "@book{Real2000,\n title={x}, % see @book{Inline2001, ...}\n}\n",
    "inside_a_field_value": (
        "@book{Real2000,\n note={superseded by @book{Ghost2001, which we have not read}},\n}\n"
    ),
}


@pytest.mark.parametrize("name", sorted(NOT_TOP_LEVEL_BIBS))
def test_only_top_level_entries_are_keys(name: str) -> None:
    keys = parse_bibtex_keys(NOT_TOP_LEVEL_BIBS[name])
    assert keys <= frozenset({"Real2000"})
    assert keys == (frozenset() if name == "inside_a_comment_block" else {"Real2000"})


def test_an_entry_without_fields_is_a_key() -> None:
    text = "@misc{Bare2001}\n@misc( Bare2002 )\n@misc{Bare2003 }\n"
    assert parse_bibtex_keys(text) == frozenset({"Bare2001", "Bare2002", "Bare2003"})


def test_parenthesis_entries() -> None:
    text = """
@book(Paren2001,
  title = {A (parenthesized) title},
  note = "a ) inside a quoted string",
)
@book(Paren2002, title = {B})
@comment(@book{Hidden2003, title = {in a parenthesis comment}})
@book{Brace2004, note = {a ) and a ( in braces}}
"""
    assert parse_bibtex_keys(text) == frozenset({"Paren2001", "Paren2002", "Brace2004"})


def test_nested_braces_in_field_values() -> None:
    text = """
@article{Outer2001,
  title = {The {CO$_2$} process {with {deeply} nested} braces},
  note = {see @misc{Nested2002, title = {inner}} and %@book{Nested2003,}},
}
@article{After2004, title = {after the nested entry}}
"""
    assert parse_bibtex_keys(text) == frozenset({"Outer2001", "After2004"})


def test_string_and_preamble_bodies_are_not_entries() -> None:
    text = """
@string{fake = "@book{StringBody2001, title = {x}}"}
@preamble{"\\newcommand{\\x}{@book{PreambleBody2002, }}"}
@STRING(other = {@book{StringBody2003,}})
@book{Real2004, journal = fake}
"""
    assert parse_bibtex_keys(text) == frozenset({"Real2004"})


def test_percent_outside_entries_starts_a_comment() -> None:
    """Outside entries a % comments out the rest of the line; inside an entry it is text."""
    text = """
@book{Real2001, title = {x}} % @book{AfterEntry2002, title = {commented out}}
  % @book{Indented2003, title = {commented out}}
@book{Real2004, note = {50 % of the cases}, url = {https://example.org/a%20b}}
@book{Real2005, title = {y}}
"""
    assert parse_bibtex_keys(text) == frozenset({"Real2001", "Real2004", "Real2005"})


def test_percent_inside_an_entry_does_not_hide_its_braces() -> None:
    """Inside an entry a % is text, so the braces after it still count.

    Here the ``{`` of ``@book{Hidden2002,`` after the ``%`` opens a brace that the next
    line's ``}`` closes, so Real2001 is never closed and swallows Later2003. Skipping the
    rest of the line after the ``%`` would close Real2001 early and accept Later2003.
    """
    text = "@book{Real2001, title = {x}, % see @book{Hidden2002,\n}\n@book{Later2003,}\n"
    assert parse_bibtex_keys(text) == frozenset({"Real2001"})


def test_text_between_entries_is_ignored() -> None:
    text = """
Free text, a stray } and ) and an address like someone@example.org are ignored.
@book{Real2001, title = {x}}
"""
    assert parse_bibtex_keys(text) == frozenset({"Real2001"})


def test_an_unclosed_entry_keeps_its_key_and_hides_the_rest() -> None:
    """An unclosed entry runs to the end of the file: its own key counts, nothing after it.

    A constant that cites a hidden entry then fails the checker instead of passing.
    """
    text = """
@book{Closed2001, title = {x}}
@book{Unclosed2002,
  title = {the closing brace is missing},
@book{Swallowed2003, title = {y}}
"""
    assert parse_bibtex_keys(text) == frozenset({"Closed2001", "Unclosed2002"})
    assert parse_bibtex_keys("@comment{never closed @book{Hidden2001,}") == frozenset()
    assert parse_bibtex_keys("@book{Truncated2001") == frozenset()
    assert parse_bibtex_keys("@book{") == frozenset()
    assert parse_bibtex_keys("@book(Unclosed2001, title = {a)}") == frozenset({"Unclosed2001"})


# Issue #570: Unclosed2002 on line 3 hides Swallowed2004.
UNCLOSED_BIB = """% fictitious bibliography
@book{Closed2001, title = {x}}
@book{Unclosed2002,
  title = {the closing brace is missing},
  note = {a {nested} brace pair},

@book{Swallowed2004, title = {y}}
"""


def test_parse_bibtex_reports_an_unclosed_entry_with_its_line_and_key() -> None:
    parsed = parse_bibtex(UNCLOSED_BIB)
    assert parsed.keys == frozenset({"Closed2001", "Unclosed2002"})
    assert parsed.keys == parse_bibtex_keys(UNCLOSED_BIB)
    assert parsed.problems == (
        BibtexProblem(line=3, entry_type="book", key="Unclosed2002", closing="}"),
    )


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (
            "\n\n@comment{never closed @book{Hidden2001,}",
            BibtexProblem(line=3, entry_type="comment", key=None, closing="}"),
        ),
        ("@book{Truncated2001", BibtexProblem(line=1, entry_type="book", key=None, closing="}")),
        ("@Book{", BibtexProblem(line=1, entry_type="Book", key=None, closing="}")),
        (
            "@misc{A,}\r\n@book(Unclosed2001, title = {a)}",
            BibtexProblem(line=2, entry_type="book", key="Unclosed2001", closing=")"),
        ),
        (
            '@string{a = "x"}\n@string(b = "y"',
            BibtexProblem(line=2, entry_type="string", key=None, closing=")"),
        ),
    ],
    ids=["comment", "truncated_key", "no_key", "parenthesis", "string"],
)
def test_parse_bibtex_reports_every_kind_of_unclosed_entry(
    text: str, problem: BibtexProblem
) -> None:
    assert parse_bibtex(text).problems == (problem,)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "% header only\n",
        "@book{Real2001, title = {x}} % @book{Commented2002,\n",
        "@comment{closed} stray } and ) text\n@book(Real2001, note = {)})\n",
        *NOT_TOP_LEVEL_BIBS.values(),
    ],
)
def test_a_well_formed_bib_has_no_problems(text: str) -> None:
    assert parse_bibtex(text).problems == ()


def test_an_unclosed_entry_gives_one_checker_error_line(tmp_path: Path) -> None:
    path = write(tmp_path, "refs.bib", UNCLOSED_BIB)
    parsed = load_bibtex(path)
    assert parsed == parse_bibtex(UNCLOSED_BIB)
    assert load_bibtex_keys(path) == parsed.keys
    (problem,) = parsed.problems
    message = bibtex_problem_error(path, problem)
    assert message == (
        f"{path}: line 3: BibTeX entry @book{{Unclosed2002 is never closed (add its closing "
        "'}'), so any entry after it is ignored"
    )
    assert message == f"{path}: {bibtex_problem_message(problem)}"
    comment = BibtexProblem(line=7, entry_type="comment", key=None, closing=")")
    assert bibtex_problem_message(comment) == (
        "line 7: BibTeX @comment is never closed (add its closing ')'), "
        "so any entry after it is ignored"
    )


@pytest.mark.parametrize("newline", [b"\r", b"\r\n"], ids=["cr", "crlf"])
def test_load_bibtex_counts_lines_of_any_line_ending(tmp_path: Path, newline: bytes) -> None:
    path = tmp_path / "refs.bib"
    path.write_bytes(newline.join([b"@book{A, t = {x}}", b"", b"@book{B,", b" t = {y},", b""]))
    assert load_bibtex(path).problems == (
        BibtexProblem(line=3, entry_type="book", key="B", closing="}"),
    )


def test_load_bibtex_keys(tmp_path: Path) -> None:
    path = write(tmp_path, "refs.bib", "% header only\n")
    assert load_bibtex_keys(path) == frozenset()


# Not valid UTF-8: a UTF-16 byte order mark in front of an entry.
NOT_UTF8_BIB = b"\xff\xfe@misc{x,}"


@pytest.mark.parametrize("kind", ["not_utf8", "directory", "missing"])
def test_an_unreadable_bib_gives_one_checker_error_line(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "refs.bib"
    if kind == "not_utf8":
        path.write_bytes(NOT_UTF8_BIB)
    elif kind == "directory":
        path.mkdir()
    try:
        load_bibtex_keys(path)
    except BIBTEX_READ_ERRORS as error:
        message = bibtex_read_error(path, error)
        without_path = bibtex_read_message(error)
    else:
        pytest.fail(f"{kind}: load_bibtex_keys did not raise")
    assert message.startswith(f"{path}: cannot read BibTeX file: ")
    assert "\n" not in message
    assert message == f"{path}: {without_path}"
    if kind == "not_utf8":
        assert "not valid UTF-8" in message


def test_repository_refs_bib_parses() -> None:
    refs = Path(__file__).resolve().parents[3] / "docs" / "theory" / "refs.bib"
    assert isinstance(load_bibtex_keys(refs), frozenset)
    assert load_bibtex(refs).problems == ()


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
