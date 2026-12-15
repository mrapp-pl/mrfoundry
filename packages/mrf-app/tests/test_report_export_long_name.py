"""``write_report_bytes`` writes a target whose name is as long as one name may be (#893)."""

from pathlib import Path

import pytest

from mrfoundry.app import report_export
from mrfoundry.app.report_export import write_report_bytes

NAME_MAX_BYTES = 255  # longest name in bytes on ext4 and APFS; NTFS allows 255 UTF-16 units


def _name(stem_char: str, suffix: str = ".html") -> str:
    """Return a name of exactly ``NAME_MAX_BYTES`` UTF-8 bytes made of ``stem_char``."""
    stem_bytes = NAME_MAX_BYTES - len(suffix.encode())
    char_bytes = len(stem_char.encode())
    pad = "r" * (stem_bytes % char_bytes)
    name = stem_char * (stem_bytes // char_bytes) + pad + suffix
    assert len(name.encode()) == NAME_MAX_BYTES
    return name


@pytest.mark.parametrize("stem_char", ["r", "ż"], ids=["ascii", "polish"])
def test_a_255_byte_name_is_written(tmp_path: Path, stem_char: str) -> None:
    output = tmp_path / _name(stem_char)

    write_report_bytes(output, b"<html></html>")

    assert output.read_bytes() == b"<html></html>"
    assert sorted(p.name for p in tmp_path.iterdir()) == [output.name]


def test_the_temporary_name_fits_and_keeps_the_random_part_and_suffix() -> None:
    for name in (_name("r"), _name("ż"), _name("😀")):
        prefix = report_export._temp_prefix(name)
        temporary = f"{prefix}{'0' * 16}.tmp"
        assert len(temporary.encode()) <= NAME_MAX_BYTES
        assert prefix.startswith(".")
        assert prefix.endswith(".")
        assert name.startswith(prefix[1:-1])  # cut at a whole character


def test_a_short_name_is_copied_whole() -> None:
    assert report_export._temp_prefix("report.html") == ".report.html."


def test_a_233_byte_name_is_copied_whole_and_a_234_byte_name_loses_one_byte() -> None:
    # 233 = 255 - len("." + "." + 16 hex digits + ".tmp")
    assert report_export._temp_prefix("a" * 233) == "." + "a" * 233 + "."
    assert report_export._temp_prefix("a" * 234) == "." + "a" * 233 + "."
