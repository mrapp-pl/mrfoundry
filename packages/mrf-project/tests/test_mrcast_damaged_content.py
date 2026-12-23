"""Damaged ``.mrcast`` archives: a successful load must return the original content.

``test_mrcast_properties.py`` checks that damaged archives raise only the documented
:class:`ProjectFileError` subclasses. That leaves a gap: a damaged archive that loads
*without* an error could silently hand back wrong data. These tests close it. The archive
is damaged (flipped bytes, truncation, appended bytes, flips confined to the local file
headers or to the central directory). Then either ``load_project`` raises a
:class:`ProjectFileError`, or the loaded ``project``, ``provenance`` and every file in
``files`` equal the original byte for byte.

The runs are fixed (``derandomize=True``), so a failure reproduces on every machine.
"""

import struct
import tempfile
import zipfile
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from mrfoundry.project import (
    CastingModelRef,
    LoadedProject,
    Project,
    ProjectFileError,
    Provenance,
    load_project,
    load_project_bytes,
    save_project,
)

_MAX_EXAMPLES = 100
# Hypothesis's per-example deadline is off: a single example can take seconds on a slow CI
# runner (4.5 s seen on windows-latest, #1701), which is not a property of the input. A real
# hang is still stopped by the timeout of the CI job.
_SETTINGS = settings(
    max_examples=_MAX_EXAMPLES,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.too_slow],
    database=None,
)

_CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
_FILES = {
    "input/part.stl": b"solid cube\nendsolid cube\n" * 4,
    "cad/riser_1.step": b"ISO-10303-21;\nEND-ISO-10303-21;\n" * 4,
    "results/field.npy": bytes(range(256)),
}
_PROJECT = Project(
    name="Damaged content",
    casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
    created_at=_CREATED_AT,
    modified_at=_CREATED_AT,
)
_PROVENANCE = Provenance()


def _make_original() -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "original.mrcast"
        save_project(_PROJECT, path, _FILES, provenance=_PROVENANCE)
        return path.read_bytes()


def _load(data: bytes) -> LoadedProject:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "damaged.mrcast"
        path.write_bytes(data)
        return load_project(path)


def _regions(data: bytes) -> tuple[list[tuple[int, int]], tuple[int, int], tuple[int, int]]:
    """Byte ranges of the local headers, the central directory entries and the end record."""
    with zipfile.ZipFile(BytesIO(data)) as archive:
        infos = archive.infolist()
    local = []
    for info in infos:
        name_len, extra_len = struct.unpack_from("<HH", data, info.header_offset + 26)
        local.append((info.header_offset, info.header_offset + 30 + name_len + extra_len))
    eocd = data.rindex(b"PK\x05\x06")
    central_start = struct.unpack_from("<I", data, eocd + 16)[0]
    return local, (central_start, eocd), (eocd, len(data))


_ORIGINAL = _make_original()
_EXPECTED = _load(_ORIGINAL)
_LOCAL_HEADERS, _CENTRAL_DIRECTORY, _END_RECORD = _regions(_ORIGINAL)


def _assert_error_or_original(data: bytes) -> None:
    try:
        loaded = _load(data)
    except ProjectFileError:
        return
    assert loaded.project == _EXPECTED.project
    assert loaded.provenance == _EXPECTED.provenance
    assert dict(loaded.files) == dict(_EXPECTED.files)


def _flipped(data: bytes, flips: list[tuple[int, int]], low: int, high: int) -> bytes:
    damaged = bytearray(data)
    for position, mask in flips:
        damaged[low + position % (high - low)] ^= mask
    return bytes(damaged)


_flips = st.lists(st.tuples(st.integers(0, 10**9), st.integers(1, 255)), min_size=1, max_size=4)


def test_original_loads_to_the_saved_content() -> None:
    assert _EXPECTED.project == _PROJECT
    assert _EXPECTED.provenance == _PROVENANCE
    assert dict(_EXPECTED.files) == _FILES


@_SETTINGS
@given(flips=_flips)
def test_byte_flips_anywhere(flips: list[tuple[int, int]]) -> None:
    _assert_error_or_original(_flipped(_ORIGINAL, flips, 0, len(_ORIGINAL)))


@_SETTINGS
@given(keep=st.integers(0, len(_ORIGINAL) - 1))
def test_truncation(keep: int) -> None:
    _assert_error_or_original(_ORIGINAL[:keep])


@_SETTINGS
@given(tail=st.binary(min_size=1, max_size=64))
def test_appended_bytes(tail: bytes) -> None:
    _assert_error_or_original(_ORIGINAL + tail)


@_SETTINGS
@given(header=st.integers(0, len(_LOCAL_HEADERS) - 1), flips=_flips)
def test_flips_in_a_local_header(header: int, flips: list[tuple[int, int]]) -> None:
    low, high = _LOCAL_HEADERS[header]
    _assert_error_or_original(_flipped(_ORIGINAL, flips, low, high))


def _comment_length_offsets() -> list[int]:
    """Position of the 2-byte "file comment length" field of every central directory entry."""
    offsets = []
    position = _CENTRAL_DIRECTORY[0]
    while position < _CENTRAL_DIRECTORY[1]:
        name_len, extra_len, comment_len = struct.unpack_from("<HHH", _ORIGINAL, position + 28)
        offsets.append(position + 32)
        position += 46 + name_len + extra_len + comment_len
    return offsets


_COMMENT_LENGTH_OFFSETS = _comment_length_offsets()
_CENTRAL_POSITIONS = [
    position
    for position in range(*_CENTRAL_DIRECTORY)
    if not any(start <= position < start + 2 for start in _COMMENT_LENGTH_OFFSETS)
]


@_SETTINGS
@given(
    flips=st.lists(
        st.tuples(st.sampled_from(_CENTRAL_POSITIONS), st.integers(1, 255)), min_size=1, max_size=4
    )
)
def test_flips_in_the_central_directory_entries(flips: list[tuple[int, int]]) -> None:
    """Every central directory byte except the comment lengths (see the test below)."""
    damaged = bytearray(_ORIGINAL)
    for position, mask in flips:
        damaged[position] ^= mask
    _assert_error_or_original(bytes(damaged))


@_SETTINGS
@given(flips=_flips)
def test_flips_in_the_end_record(flips: list[tuple[int, int]]) -> None:
    low, high = _END_RECORD
    _assert_error_or_original(_flipped(_ORIGINAL, flips, low, high))


def test_comment_length_flip_does_not_silently_drop_a_file() -> None:
    """Reproducer found by hypothesis: one bit, 5 entries become 4; must raise an error."""
    damaged = bytearray(_ORIGINAL)
    damaged[_COMMENT_LENGTH_OFFSETS[-2] + 1] ^= 1  # comment length of "input/part.stl": +256
    _assert_error_or_original(bytes(damaged))


def test_load_project_bytes_wraps_a_negative_seek() -> None:
    damaged = bytearray(_ORIGINAL)
    damaged[_END_RECORD[0] + 16] ^= 1  # offset of the central directory in the end record
    with pytest.raises(ProjectFileError):
        load_project_bytes(bytes(damaged), name="damaged.mrcast")
