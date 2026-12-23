"""Tests for TOML files that are not valid UTF-8 or start with a byte order mark (issue #646).

The materials loader and the foundry profile loader treat such a file as #637 made the
constants loader treat it: a load error with a clear message that names the file, not an
uncaught ``UnicodeDecodeError`` or a misleading "invalid TOML". The shared reader in
:mod:`mrfoundry.core.tomlfile` is tested directly too. A file whose arrays or inline tables
are nested too deeply for the parser is the loader's own error as well, not a raw
``RecursionError`` (issue #1580). Every material, profile, value and key here is fictitious,
made up for the tests.
"""

import errno
import os
import shutil
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.core.constants import ConstantsLoadError, load_constants, load_constants_file
from mrfoundry.core.materials import MaterialLoadError, load_material_file, load_materials
from mrfoundry.core.profile import (
    ProfileLoadError,
    canonical_file_hash,
    load_manifest,
    load_profile,
    profile_content_hash,
    read_profile_file,
)
from mrfoundry.core.tomlfile import load_toml_file, read_toml_text

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILE_B = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"

UTF8_BOM = b"\xef\xbb\xbf"
DEGREE_CP1250 = b"\xb0"
"""The degree sign saved as Windows-1250: one byte that is not valid UTF-8 there."""

# A fictitious alloy whose description holds a non-ASCII character (a degree sign), so its
# bytes depend on the encoding the file is saved in.
ALLOY = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "other"
description = "Fictitious alloy for tests at 20 to 30 °C, not a real material."

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""
ALLOY_FILE = "example_fictitious_alloy.toml"


class FixtureError(Exception):
    """The error type the tests pass to the shared reader."""

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def write_bytes(directory: Path, name: str, data: bytes) -> Path:
    path = directory / name
    path.write_bytes(data)
    return path


def not_utf8_message(data: bytes) -> str:
    """The start of the message for ``data`` whose first invalid byte is the degree sign."""
    return f"not valid UTF-8 (invalid start byte at byte {data.index(DEGREE_CP1250)})"


BOM_MESSAGE = "starts with a UTF-8 byte order mark (BOM); save the file as UTF-8 without BOM"


# ---------------------------------------------------------------------------
# The shared reader
# ---------------------------------------------------------------------------


def test_the_reader_loads_non_ascii_utf8_with_crlf_line_endings(tmp_path: Path) -> None:
    data = ALLOY.replace("\n", "\r\n").encode("utf-8")
    raw = load_toml_file(write_bytes(tmp_path, "a.toml", data), FixtureError)
    assert raw["description"] == "Fictitious alloy for tests at 20 to 30 °C, not a real material."


def test_the_reader_reports_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    data = ALLOY.encode("cp1250")
    path = write_bytes(tmp_path, "a.toml", data)
    for read in (read_toml_text, load_toml_file):
        with pytest.raises(FixtureError) as info:
            read(path, FixtureError)
        assert info.value.path == path
        assert info.value.message == f"{not_utf8_message(data)}; save the file as UTF-8"
        assert isinstance(info.value.__cause__, UnicodeDecodeError)


def test_the_reader_reports_a_byte_order_mark(tmp_path: Path) -> None:
    path = write_bytes(tmp_path, "a.toml", UTF8_BOM + ALLOY.encode("utf-8"))
    for read in (read_toml_text, load_toml_file):
        with pytest.raises(FixtureError) as info:
            read(path, FixtureError)
        assert info.value.message == BOM_MESSAGE


def test_the_reader_reports_a_missing_file_and_invalid_toml(tmp_path: Path) -> None:
    missing = tmp_path / "missing.toml"
    with pytest.raises(FixtureError, match="cannot read file: ") as info:
        load_toml_file(missing, FixtureError)
    assert isinstance(info.value.__cause__, OSError)
    # A byte order mark later in the file is not the BOM case: it is invalid TOML.
    data = ALLOY.encode("utf-8") + UTF8_BOM + b"\n"
    with pytest.raises(FixtureError, match=r"^.*: invalid TOML: "):
        load_toml_file(write_bytes(tmp_path, "a.toml", data), FixtureError)
    assert read_toml_text(tmp_path / "a.toml", FixtureError).endswith(UTF8_BOM.decode() + "\n")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
@pytest.mark.parametrize("through_symlink", [False, True])
def test_the_reader_does_not_open_a_named_pipe(tmp_path: Path, through_symlink: bool) -> None:
    """Reading a named pipe would wait for a writer forever (#710)."""
    pipe = tmp_path / "pipe.toml"
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    path = pipe
    if through_symlink:
        path = tmp_path / "link.toml"
        path.symlink_to(pipe)
    errors: list[FixtureError] = []

    def read_and_record() -> None:
        for read in (read_toml_text, load_toml_file):
            try:
                read(path, FixtureError)
            except FixtureError as error:
                errors.append(error)

    worker = threading.Thread(target=read_and_record, daemon=True)
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "the reader hangs on a named pipe"
    assert [(error.path, error.message) for error in errors] == [
        (path, "not a regular file"),
        (path, "not a regular file"),
    ]


def test_the_reader_reports_a_directory_as_before(tmp_path: Path) -> None:
    """A directory cannot make a read wait, so it keeps the operating system's message."""
    with pytest.raises(FixtureError, match="cannot read file: ") as info:
        read_toml_text(tmp_path, FixtureError)
    assert isinstance(info.value.__cause__, OSError)


TOO_LONG_NAME = "x" * 300 + ".toml"
"""A file name longer than the 255 bytes most file systems allow, so a lookup fails with
``ENAMETOOLONG`` rather than ``ENOENT``."""

NUL_NAME = "alloy\x00.toml"
"""A file name with a NUL byte, which no file system allows: the lookup raises ``ValueError``."""

BAD_NAMES = [
    pytest.param(TOO_LONG_NAME, OSError, id="too-long"),
    pytest.param(NUL_NAME, ValueError, id="nul-byte"),
]


@pytest.mark.parametrize(("name", "cause_type"), BAD_NAMES)
def test_the_reader_reports_a_name_it_cannot_look_up(
    tmp_path: Path, name: str, cause_type: type[Exception]
) -> None:
    """Every error behind a lookup is the loader's own error, not only a missing file."""
    path = tmp_path / name
    for read in (read_toml_text, load_toml_file):
        with pytest.raises(FixtureError, match="cannot read file: ") as info:
            read(path, FixtureError)
        assert info.value.path == path
        assert isinstance(info.value.__cause__, cause_type)


@pytest.mark.parametrize(("name", "cause_type"), BAD_NAMES)
@pytest.mark.parametrize(
    ("load", "error_type"),
    [
        pytest.param(load_material_file, MaterialLoadError, id="material"),
        pytest.param(load_constants_file, ConstantsLoadError, id="constants"),
        pytest.param(
            lambda path: read_profile_file(path, "process"), ProfileLoadError, id="profile"
        ),
    ],
)
def test_a_loader_reports_a_name_it_cannot_look_up_as_its_own_error(
    tmp_path: Path,
    load: Callable[[Path], object],
    error_type: type[Exception],
    name: str,
    cause_type: type[Exception],
) -> None:
    with pytest.raises(error_type, match="cannot read file: ") as info:
        load(tmp_path / name)
    assert isinstance(info.value.__cause__, cause_type)


def test_the_reader_reports_a_file_it_may_not_look_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file in a directory without search permission fails its lookup with ``EACCES``.

    The tests may run as root, which ignores permissions, so the lookup failure is simulated.
    The simulation assumes the reader looks the file up through ``Path.stat``; a reader that
    called ``os.stat`` instead would make this test fail, not pass falsely.
    """
    path = write_bytes(tmp_path, ALLOY_FILE, ALLOY.encode("utf-8"))
    real_stat = Path.stat

    def stat_denied(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if self == path:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(self))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_denied)
    with pytest.raises(FixtureError, match="cannot read file: ") as info:
        read_toml_text(path, FixtureError)
    assert isinstance(info.value.__cause__, PermissionError)


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------


def test_a_non_ascii_utf8_material_loads(tmp_path: Path) -> None:
    material = load_material_file(write_bytes(tmp_path, ALLOY_FILE, ALLOY.encode("utf-8")))
    assert material.description is not None
    assert "°C" in material.description


def test_a_material_file_that_is_not_utf8_is_a_load_error(tmp_path: Path) -> None:
    data = ALLOY.encode("cp1250")
    path = write_bytes(tmp_path, ALLOY_FILE, data)
    with pytest.raises(MaterialLoadError) as info:
        load_material_file(path)
    assert info.value.path == path
    assert info.value.message == f"{not_utf8_message(data)}; save the file as UTF-8"
    assert str(info.value).startswith(f"{path}: not valid UTF-8")
    assert isinstance(info.value.__cause__, UnicodeDecodeError)


def test_a_material_file_with_a_byte_order_mark_is_a_clear_load_error(tmp_path: Path) -> None:
    path = write_bytes(tmp_path, ALLOY_FILE, UTF8_BOM + ALLOY.encode("utf-8"))
    with pytest.raises(MaterialLoadError) as info:
        load_material_file(path)
    assert info.value.path == path
    assert info.value.message == BOM_MESSAGE


@pytest.mark.parametrize(
    "data",
    [ALLOY.encode("cp1250"), UTF8_BOM + ALLOY.encode("utf-8")],
    ids=["cp1250", "bom"],
)
def test_a_badly_encoded_user_layer_file_names_that_file(tmp_path: Path, data: bytes) -> None:
    public = tmp_path / "public"
    public.mkdir()
    write_bytes(public, ALLOY_FILE, ALLOY.encode("utf-8"))
    user = tmp_path / "user"
    user.mkdir()
    path = write_bytes(user, ALLOY_FILE, data)
    assert len(load_materials(public)) == 1
    with pytest.raises(MaterialLoadError) as info:
        load_materials(public, user)
    assert info.value.path == path
    assert info.value.message.startswith(("not valid UTF-8", "starts with a UTF-8 byte order"))


# ---------------------------------------------------------------------------
# Foundry profile
# ---------------------------------------------------------------------------

EQUIPMENT = Path("process") / "equipment.toml"
STEEL_B = Path("materials") / "fictitious_steel_b.toml"


def copy_profile(target: Path) -> Path:
    shutil.copytree(PROFILE_B, target)
    return target


def save_as_cp1250(path: Path) -> bytes:
    """Re-save ``path`` as Windows-1250 with a degree sign in a comment; return the bytes."""
    data = ("# FICTITIOUS, at 20 °C\n" + path.read_text(encoding="utf-8")).encode("cp1250")
    path.write_bytes(data)
    return data


def add_bom(path: Path) -> None:
    path.write_bytes(UTF8_BOM + path.read_bytes())


def test_a_manifest_that_is_not_utf8_is_a_profile_load_error(tmp_path: Path) -> None:
    profile = copy_profile(tmp_path / "b")
    data = save_as_cp1250(profile / "profile.toml")
    with pytest.raises(ProfileLoadError) as info:
        load_manifest(profile)
    assert info.value.path == profile / "profile.toml"
    assert info.value.message == f"{not_utf8_message(data)}; save the file as UTF-8"


def test_a_manifest_with_a_byte_order_mark_is_a_profile_load_error(tmp_path: Path) -> None:
    profile = copy_profile(tmp_path / "b")
    add_bom(profile / "profile.toml")
    with pytest.raises(ProfileLoadError) as info:
        load_manifest(profile)
    assert info.value.path == profile / "profile.toml"
    assert info.value.message == BOM_MESSAGE


@pytest.mark.parametrize("encoding", ["cp1250", "bom"])
def test_a_badly_encoded_data_file_is_a_profile_load_error(tmp_path: Path, encoding: str) -> None:
    profile = copy_profile(tmp_path / "b")
    path = profile / EQUIPMENT
    if encoding == "cp1250":
        data = save_as_cp1250(path)
        expected = f"{not_utf8_message(data)}; save the file as UTF-8"
    else:
        add_bom(path)
        expected = BOM_MESSAGE
    for read in (
        lambda: read_profile_file(path, "process"),
        lambda: canonical_file_hash(path),
        lambda: profile_content_hash(profile),
        lambda: load_profile(profile, public_materials_dir=PUBLIC_MATERIALS),
    ):
        with pytest.raises(ProfileLoadError) as info:
            read()
        assert info.value.path == path
        assert info.value.message == expected


@pytest.mark.parametrize("encoding", ["cp1250", "bom"])
def test_a_badly_encoded_profile_material_is_a_profile_load_error(
    tmp_path: Path, encoding: str
) -> None:
    profile = copy_profile(tmp_path / "b")
    path = profile / STEEL_B
    if encoding == "cp1250":
        save_as_cp1250(path)
    else:
        add_bom(path)
    with pytest.raises(ProfileLoadError) as info:
        load_profile(profile, public_materials_dir=PUBLIC_MATERIALS)
    assert info.value.path == path
    assert info.value.message.startswith(("not valid UTF-8", "starts with a UTF-8 byte order"))


# ---------------------------------------------------------------------------
# Nesting too deep for the parser (#1580)
# ---------------------------------------------------------------------------

NESTING_DEPTH = sys.getrecursionlimit() // 2
"""Half the recursion limit: about 1 KB of brackets, and still too deep for ``tomllib``, which
needs more than one Python frame per level of nesting."""

DEEP_FILE = "deep.toml"

NESTED_TOO_DEEPLY_MESSAGE = "invalid TOML: arrays or inline tables are nested too deeply to parse"


def deeply_nested(kind: str) -> str:
    """One key whose value nests ``NESTING_DEPTH`` arrays or inline tables."""
    if kind == "arrays":
        return "a = " + "[" * NESTING_DEPTH + "]" * NESTING_DEPTH + "\n"
    return "a = " + "{ b = " * NESTING_DEPTH + "1" + " }" * NESTING_DEPTH + "\n"


@pytest.mark.parametrize("kind", ["arrays", "inline-tables"])
def test_the_reader_reports_nesting_too_deep_for_the_parser(tmp_path: Path, kind: str) -> None:
    path = tmp_path / DEEP_FILE
    path.write_text(deeply_nested(kind), encoding="utf-8")
    assert len(path.read_bytes()) < 8 * 1024
    with pytest.raises(FixtureError) as info:
        load_toml_file(path, FixtureError)
    assert info.value.path == path
    assert info.value.message == NESTED_TOO_DEEPLY_MESSAGE
    assert isinstance(info.value.__cause__, RecursionError)


def deep_constants_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "constants"
    directory.mkdir()
    (directory / DEEP_FILE).write_text(deeply_nested("arrays"), encoding="utf-8")
    return directory


def deep_materials_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "materials"
    directory.mkdir()
    write_bytes(directory, ALLOY_FILE, ALLOY.encode("utf-8"))
    (directory / DEEP_FILE).write_text(deeply_nested("arrays"), encoding="utf-8")
    return directory


def deep_profile(tmp_path: Path) -> Path:
    profile = copy_profile(tmp_path / "b")
    (profile / "process" / DEEP_FILE).write_text(deeply_nested("arrays"), encoding="utf-8")
    return profile


PROCESS_DEEP_FILE = Path("process") / DEEP_FILE


@pytest.mark.parametrize(
    ("make", "load", "error_type", "deep_path"),
    [
        pytest.param(
            deep_constants_dir,
            lambda directory: load_constants_file(directory / DEEP_FILE),
            ConstantsLoadError,
            Path(DEEP_FILE),
            id="constants-file",
        ),
        pytest.param(
            deep_constants_dir, load_constants, ConstantsLoadError, Path(DEEP_FILE), id="constants"
        ),
        pytest.param(
            deep_materials_dir,
            lambda directory: load_material_file(directory / DEEP_FILE),
            MaterialLoadError,
            Path(DEEP_FILE),
            id="material-file",
        ),
        pytest.param(
            deep_materials_dir, load_materials, MaterialLoadError, Path(DEEP_FILE), id="materials"
        ),
        pytest.param(
            deep_profile,
            lambda profile: read_profile_file(profile / PROCESS_DEEP_FILE, "process"),
            ProfileLoadError,
            PROCESS_DEEP_FILE,
            id="profile-file",
        ),
        pytest.param(
            deep_profile,
            lambda profile: load_profile(profile, public_materials_dir=PUBLIC_MATERIALS),
            ProfileLoadError,
            PROCESS_DEEP_FILE,
            id="profile",
        ),
    ],
)
def test_a_loader_reports_nesting_too_deep_as_its_own_error(
    tmp_path: Path,
    make: Callable[[Path], Path],
    load: Callable[[Path], object],
    error_type: type[Exception],
    deep_path: Path,
) -> None:
    """Each loader names the deeply nested file, not a ``RecursionError`` from ``tomllib``."""
    directory = make(tmp_path)
    with pytest.raises(error_type) as info:
        load(directory)
    error: Any = info.value
    assert error.path == directory / deep_path
    assert error.message == NESTED_TOO_DEEPLY_MESSAGE
    assert isinstance(error.__cause__, RecursionError)
