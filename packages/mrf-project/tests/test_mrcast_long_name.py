"""``save_project`` writes a target whose name is as long as one name may be (#893)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import CastingModelRef, Project, archive, load_project, save_project

NAME_MAX_BYTES = 255  # longest name in bytes on ext4 and APFS; NTFS allows 255 UTF-16 units
CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
FILES = {"input/a.stl": b"solid\nendsolid\n"}


def _project() -> Project:
    return Project(
        name="long name",
        casting_model=CastingModelRef(path="input/a.stl", original_units="mm", scale_to_m=1.0e-3),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


def _name(stem_char: str, suffix: str = ".mrcast") -> str:
    """Return a name of exactly ``NAME_MAX_BYTES`` UTF-8 bytes made of ``stem_char``."""
    stem_bytes = NAME_MAX_BYTES - len(suffix.encode())
    char_bytes = len(stem_char.encode())
    name = stem_char * (stem_bytes // char_bytes) + "q" * (stem_bytes % char_bytes) + suffix
    assert len(name.encode()) == NAME_MAX_BYTES
    return name


@pytest.mark.parametrize("stem_char", ["q", "ż"], ids=["ascii", "polish"])
def test_a_255_byte_name_is_saved(tmp_path: Path, stem_char: str) -> None:
    target = tmp_path / _name(stem_char)

    save_project(_project(), target, FILES)

    assert load_project(target).project.name == "long name"
    assert sorted(p.name for p in tmp_path.iterdir()) == [target.name]


def test_the_temporary_name_fits_and_keeps_the_random_part_and_suffix() -> None:
    for name in (_name("q"), _name("ż"), _name("😀")):
        prefix = archive._temp_prefix(name)
        assert len(f"{prefix}{'0' * 16}.tmp".encode()) <= NAME_MAX_BYTES
        assert name.startswith(prefix[1:-1])  # cut at a whole character


def test_a_short_name_is_copied_whole() -> None:
    assert archive._temp_prefix("p.mrcast") == ".p.mrcast."


def test_a_233_byte_name_is_copied_whole_and_a_234_byte_name_loses_one_byte() -> None:
    # 233 = 255 - len("." + "." + 16 hex digits + ".tmp")
    assert archive._temp_prefix("a" * 233) == "." + "a" * 233 + "."
    assert archive._temp_prefix("a" * 234) == "." + "a" * 233 + "."
