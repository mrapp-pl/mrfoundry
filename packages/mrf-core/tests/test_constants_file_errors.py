"""Tests for the error paths of ``load_constants_file`` (issue #637, findings 1 and 7 of #247).

A constants file that is not valid UTF-8, or that starts with a UTF-8 byte order mark, is a
:class:`ConstantsLoadError` with a clear message, not an uncaught ``UnicodeDecodeError`` or a
misleading "invalid TOML". A schema error in a file with one entry no longer adds a false
"at least 1 item" message. All files are fixtures written to ``tmp_path``; their values and
keys are made up for the tests.
"""

from pathlib import Path

import pytest

from mrfoundry.core.constants import ConstantsLoadError, load_constants_file

# The description holds a non-ASCII character (a degree sign), so its bytes depend on the
# encoding the file is saved in.
NON_ASCII_ENTRY = """
[[constants]]
id = "fixture_length_m"
value = 0.5
unit = "m"
description = "Test fixture for 20 to 30 °C, not a real constant."
confidence = "medium"
source = { bibtex_key = "Fixture2000", page = "12" }
valid_range = { min = 0.0, max = 1.0, unit = "m" }
"""

UTF8_BOM = b"\xef\xbb\xbf"


def write_bytes(directory: Path, name: str, data: bytes) -> Path:
    path = directory / name
    path.write_bytes(data)
    return path


def test_a_non_ascii_utf8_file_loads(tmp_path: Path) -> None:
    path = write_bytes(tmp_path, "a.toml", NON_ASCII_ENTRY.encode("utf-8"))
    (constant,) = load_constants_file(path)
    assert constant.description == "Test fixture for 20 to 30 °C, not a real constant."


def test_crlf_line_endings_still_load(tmp_path: Path) -> None:
    data = NON_ASCII_ENTRY.replace("\n", "\r\n").encode("utf-8")
    (constant,) = load_constants_file(write_bytes(tmp_path, "a.toml", data))
    assert constant.id == "fixture_length_m"


def test_a_file_that_is_not_utf8_is_a_load_error(tmp_path: Path) -> None:
    # Saved as Windows-1250, the degree sign is the single byte 0xB0, not valid UTF-8 there.
    data = NON_ASCII_ENTRY.encode("cp1250")
    path = write_bytes(tmp_path, "a.toml", data)
    with pytest.raises(ConstantsLoadError) as info:
        load_constants_file(path)
    assert info.value.path == path
    position = data.index(b"\xb0")
    assert info.value.message.startswith(f"not valid UTF-8 (invalid start byte at byte {position})")
    assert str(info.value).startswith(f"{path}: not valid UTF-8")
    assert isinstance(info.value.__cause__, UnicodeDecodeError)


def test_a_utf8_byte_order_mark_is_a_clear_load_error(tmp_path: Path) -> None:
    path = write_bytes(tmp_path, "a.toml", UTF8_BOM + NON_ASCII_ENTRY.encode("utf-8"))
    with pytest.raises(ConstantsLoadError) as info:
        load_constants_file(path)
    assert info.value.path == path
    assert info.value.message.startswith("starts with a UTF-8 byte order mark")
    assert "invalid TOML" not in info.value.message


def test_a_byte_order_mark_later_in_the_file_is_still_invalid_toml(tmp_path: Path) -> None:
    data = NON_ASCII_ENTRY.encode("utf-8") + UTF8_BOM + b"\n"
    with pytest.raises(ConstantsLoadError, match="invalid TOML"):
        load_constants_file(write_bytes(tmp_path, "a.toml", data))


# Each case turns the one entry of NON_ASCII_ENTRY into an invalid one: (old, new, message).
SINGLE_ENTRY_ERRORS = {
    "value_nan": ("value = 0.5", "value = nan", "constants.0.value: Value error, value must be"),
    "non_si_unit": ('unit = "m"\n', 'unit = "mm"\n', "constants.0.unit"),
    "missing_source": ('source = { bibtex_key = "Fixture2000", page = "12" }\n', "", "source"),
}


@pytest.mark.parametrize("case", sorted(SINGLE_ENTRY_ERRORS))
def test_a_bad_single_entry_does_not_claim_the_file_is_empty(tmp_path: Path, case: str) -> None:
    old, new, expected = SINGLE_ENTRY_ERRORS[case]
    text = NON_ASCII_ENTRY.replace(old, new, 1)
    assert text != NON_ASCII_ENTRY
    path = write_bytes(tmp_path, "a.toml", text.encode("utf-8"))
    with pytest.raises(ConstantsLoadError) as info:
        load_constants_file(path)
    assert expected in info.value.message
    assert "at least 1 item" not in info.value.message
    assert "; constants:" not in info.value.message


def test_two_bad_entries_report_both_and_nothing_else(tmp_path: Path) -> None:
    first = NON_ASCII_ENTRY.replace("value = 0.5", "value = nan")
    second = first.replace("fixture_length_m", "fixture_other_m")
    path = write_bytes(tmp_path, "a.toml", (first + second).encode("utf-8"))
    with pytest.raises(ConstantsLoadError) as info:
        load_constants_file(path)
    parts = info.value.message.split("; ")
    assert [part.split(":", 1)[0] for part in parts] == ["constants.0.value", "constants.1.value"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            "constants = []\n",
            "constants: Tuple should have at least 1 item after validation, not 0",
        ),
        ("", "constants: Field required"),
        ("# only a comment\n", "constants: Field required"),
    ],
    ids=["empty_array", "empty_file", "comment_only"],
)
def test_a_file_without_constants_still_says_so(tmp_path: Path, text: str, message: str) -> None:
    path = write_bytes(tmp_path, "a.toml", text.encode("utf-8"))
    with pytest.raises(ConstantsLoadError) as info:
        load_constants_file(path)
    assert info.value.message == message
