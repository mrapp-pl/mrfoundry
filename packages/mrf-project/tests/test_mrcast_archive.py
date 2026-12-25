"""Tests for saving and loading ``.mrcast`` project files."""

import errno
import hashlib
import json
import os
import re
import stat
import sys
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    ArchiveTooLargeError,
    CastingModelRef,
    CorruptedProjectError,
    NewerSchemaVersionError,
    Project,
    ProjectFileError,
    Provenance,
    ProvenanceStep,
    UnsafeArchiveError,
    UnsupportedSchemaVersionError,
    archive,
    load_project,
    load_project_bytes,
    save_project,
    validate_cad_file_name,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODIFIED_AT = datetime(2027, 1, 16, 14, 0, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"
STEP_BYTES = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
# A few kilobytes of repetitive text, so DEFLATE has real work to do and two zlib builds
# that choose matches differently produce different bytes.
LARGE_STL_BYTES = (
    "solid strip\n"
    + "".join(
        f"facet normal 0 0 1\nouter loop\nvertex {i} 0 0\nvertex {i + 1} 0 0\n"
        f"vertex {i} 1 0\nendloop\nendfacet\n"
        for i in range(64)
    )
    + "endsolid strip\n"
).encode("ascii")
PINNED_SAVE_SHA256 = "62209b33a8351b2f060cb5643d617f3790c15cbf53bd3bc0458f7f794bda988a"
"""SHA-256 of the archive saved by ``test_save_matches_the_pinned_digest``."""


@pytest.fixture
def project() -> Project:
    return Project(
        name="Bracket T0",
        casting_model=CastingModelRef(
            path="input/bracket.stl", original_units="mm", scale_to_m=1.0e-3
        ),
        alloy_id="placeholder-alloy",
        created_at=CREATED_AT,
        modified_at=MODIFIED_AT,
    )


@pytest.fixture
def provenance() -> Provenance:
    return Provenance(
        tool_versions={"mrfoundry": "0.0.0", "python": "3.13"},
        steps=[
            ProvenanceStep(
                name="import",
                timestamp=CREATED_AT,
                parameters={"original_units": "mm", "scale_to_m": 1.0e-3},
                outputs=["input/bracket.stl"],
            )
        ],
    )


@pytest.fixture
def files() -> dict[str, bytes]:
    return {"input/bracket.stl": STL_BYTES, "cad/riser_1.step": STEP_BYTES}


def _write_zip(path: Path, entries: dict[str, bytes], *, stored: bool = False) -> Path:
    """Write a raw ZIP archive with exactly ``entries``, bypassing all checks."""
    compression = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = compression
            archive.writestr(info, content)
    return path


def _project_json(**overrides: Any) -> bytes:
    data: dict[str, Any] = {
        "schema_version": 1,
        "name": "Raw project",
        "units": "SI",
        "casting_model": None,
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": MODIFIED_AT.isoformat(),
    }
    data.update(overrides)
    return json.dumps(data).encode("utf-8")


def _valid_entries(**extra: bytes) -> dict[str, bytes]:
    return {"project.json": _project_json(), "provenance.json": b"{}", **extra}


# --- round trip -------------------------------------------------------------------------


def test_round_trip_preserves_everything(
    tmp_path: Path, project: Project, provenance: Provenance, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files, provenance=provenance)

    loaded = load_project(path)

    assert loaded.project == project
    assert loaded.provenance == provenance
    assert dict(loaded.files) == files


def test_load_project_bytes_reads_the_same_as_load_project(
    tmp_path: Path, project: Project, provenance: Provenance, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files, provenance=provenance)

    assert load_project_bytes(path.read_bytes(), name=path) == load_project(path)


def test_load_project_bytes_names_the_file_in_errors(tmp_path: Path) -> None:
    with pytest.raises(CorruptedProjectError, match=r"gone.mrcast"):
        load_project_bytes(b"not a zip", name=tmp_path / "gone.mrcast")


def test_saved_archive_has_the_documented_layout(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        project_data = json.loads(archive.read("project.json"))

    assert names == ["project.json", "provenance.json", "cad/riser_1.step", "input/bracket.stl"]
    assert project_data["schema_version"] == CURRENT_SCHEMA_VERSION
    assert project_data["analyses"] == []
    assert project_data["units"] == "SI"
    assert project_data["casting_model"]["scale_to_m"] == pytest.approx(1.0e-3)


def test_round_trip_without_casting_model_or_files(tmp_path: Path) -> None:
    project = Project(name="Empty", created_at=CREATED_AT, modified_at=MODIFIED_AT)
    path = tmp_path / "empty.mrcast"
    save_project(project, path, {})

    loaded = load_project(path)

    assert loaded.project == project
    assert loaded.provenance == Provenance()
    assert dict(loaded.files) == {}


def test_save_is_reproducible(tmp_path: Path, project: Project, files: dict[str, bytes]) -> None:
    first, second = tmp_path / "a.mrcast", tmp_path / "b.mrcast"
    save_project(project, first, files)
    save_project(project, second, dict(reversed(list(files.items()))))

    assert first.read_bytes() == second.read_bytes()


def test_save_is_identical_on_every_platform(
    tmp_path: Path,
    project: Project,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # zipfile.ZipInfo picks create_system from sys.platform when it is constructed.
    digests: dict[str, str] = {}
    for platform in ("win32", "linux"):
        monkeypatch.setattr(sys, "platform", platform)
        target = tmp_path / f"{platform}.mrcast"
        save_project(project, target, files)
        digests[platform] = hashlib.sha256(target.read_bytes()).hexdigest()

    assert digests["win32"] == digests["linux"]


def test_save_matches_the_pinned_digest(
    tmp_path: Path, project: Project, provenance: Provenance, files: dict[str, bytes]
) -> None:
    """The saved bytes are the same on every CI runner.

    The comparison above runs in one process, so it cannot see a difference that
    depends on the real platform, such as the DEFLATE output of the zlib build that
    CPython links on Linux and on Windows. Pinning the digest makes the Linux and
    Windows runners check each other.

    This is a regression check of the archive writer, not a golden file. When an
    intended change to the archive format (layout, JSON serialization, ZIP headers,
    compression) moves the digest, update ``PINNED_SAVE_SHA256`` in the same PR and
    say why in its description. If only one platform disagrees, do not pin a digest
    per platform: report both digests and the ``zlib.ZLIB_RUNTIME_VERSION`` of each
    runner.

    A Python or dependency upgrade (for example pydantic, which writes the JSON, or a
    CPython build that links another zlib) can move the digest on every platform.
    Treat that like a format change: check that files saved before and after the
    upgrade still load both ways, then update the digest and say why.
    """
    path = tmp_path / "bracket.mrcast"
    save_project(
        project, path, {**files, "input/strip.stl": LARGE_STL_BYTES}, provenance=provenance
    )

    assert hashlib.sha256(path.read_bytes()).hexdigest() == PINNED_SAVE_SHA256


def test_save_overwrites_and_leaves_no_temporary_files(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    renamed = project.model_copy(update={"name": "Bracket T0 rev B"})
    save_project(renamed, path, files)

    assert load_project(path).project.name == "Bracket T0 rev B"
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_saved_file_mode_follows_the_umask(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)

    mask = os.umask(0)
    os.umask(mask)
    assert stat.S_IMODE(path.stat().st_mode) == 0o666 & ~mask


@pytest.fixture
def umask_value(request: pytest.FixtureRequest) -> Iterator[int]:
    """Set the process umask to ``request.param`` for one test and restore it after."""
    previous = os.umask(request.param)
    try:
        yield request.param
    finally:
        os.umask(previous)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
@pytest.mark.parametrize("umask_value", [0o022, 0o002, 0o011], indirect=True, ids=oct)
@pytest.mark.parametrize("mode", [0o600, 0o660, 0o640, 0o755], ids=oct)
def test_save_over_an_existing_file_keeps_its_mode(
    tmp_path: Path, project: Project, files: dict[str, bytes], umask_value: int, mode: int
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    assert stat.S_IMODE(path.stat().st_mode) == 0o666 & ~umask_value
    path.chmod(mode)

    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)

    assert stat.S_IMODE(path.stat().st_mode) == mode
    assert load_project(path).project.name == "Bracket T0 rev B"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
@pytest.mark.parametrize("umask_value", [0o022, 0o077], indirect=True, ids=oct)
def test_save_of_a_new_file_still_follows_the_umask(
    tmp_path: Path, project: Project, files: dict[str, bytes], umask_value: int
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)

    assert stat.S_IMODE(path.stat().st_mode) == 0o666 & ~umask_value


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
@pytest.mark.parametrize("umask_value", [0o022], indirect=True, ids=oct)
def test_save_over_a_read_only_file_succeeds_and_keeps_it_read_only(
    tmp_path: Path, project: Project, files: dict[str, bytes], umask_value: int
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    path.chmod(0o444)

    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)

    assert stat.S_IMODE(path.stat().st_mode) == 0o444
    assert load_project(path).project.name == "Bracket T0 rev B"
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
@pytest.mark.parametrize("umask_value", [0o022], indirect=True, ids=oct)
def test_save_does_not_copy_set_id_or_sticky_bits(
    tmp_path: Path, project: Project, files: dict[str, bytes], umask_value: int
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    try:
        path.chmod(0o640 | stat.S_ISUID | stat.S_ISVTX)
    except OSError:  # BSD and macOS refuse the sticky bit on a file for non-root users
        pytest.skip("the file system does not take set-user-ID and sticky bits")
    if stat.S_IMODE(path.stat().st_mode) != 0o640 | stat.S_ISUID | stat.S_ISVTX:
        pytest.skip("the file system does not keep set-user-ID and sticky bits")

    save_project(project, path, files)

    assert stat.S_IMODE(path.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes and symbolic links")
@pytest.mark.parametrize("umask_value", [0o022, 0o011], indirect=True, ids=oct)
@pytest.mark.parametrize("mode", [0o600, 0o660], ids=oct)
def test_save_through_a_symbolic_link_keeps_the_mode_of_its_target(
    tmp_path: Path, project: Project, files: dict[str, bytes], umask_value: int, mode: int
) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    target = real_dir / "bracket.mrcast"
    save_project(project, target, files)
    target.chmod(mode)
    link = tmp_path / "link.mrcast"
    link.symlink_to(target)

    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), link, files)

    assert link.is_symlink()
    assert stat.S_IMODE(target.stat().st_mode) == mode
    assert load_project(target).project.name == "Bracket T0 rev B"


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners only")
def test_save_as_root_keeps_the_owner_and_group_of_the_file(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that os.chown exists
        return
    if os.geteuid() != 0:
        pytest.skip("needs root to set owners")
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    os.chown(path, 65534, 65533)
    path.chmod(0o600)

    save_project(project, path, files)

    status = path.stat()
    assert (status.st_uid, status.st_gid) == (65534, 65533)
    assert stat.S_IMODE(status.st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners and file modes only")
@pytest.mark.parametrize("may_give_away", [True, False], ids=["owner-and-group", "group-only"])
def test_save_does_not_swap_the_owner_and_the_group_of_the_file(
    tmp_path: Path,
    project: Project,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    may_give_away: bool,
) -> None:
    # Setting a foreign owner needs root, which CI does not have, so the owners are simulated.
    # The two IDs differ from each other even where the test user's own IDs are the same number.
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    path.chmod(0o660)
    created = path.stat()
    owner = max(created.st_uid, created.st_gid) + 1
    group = owner + 1
    saved_ids = {stat.ST_UID: created.st_uid, stat.ST_GID: created.st_gid}
    chowns: list[tuple[int, int]] = []
    real_existing = archive.existing_regular_file
    real_fstat = os.fstat

    def with_ids(status: os.stat_result, ids: dict[int, int]) -> os.stat_result:
        values = list(status)
        for index, value in ids.items():
            values[index] = value
        return os.stat_result(values)

    def foreign_file(target: Path) -> os.stat_result | None:
        status = real_existing(target)
        assert status is not None
        return with_ids(status, {stat.ST_UID: owner, stat.ST_GID: group})

    def fchown(_fd: int, uid: int, gid: int) -> None:
        chowns.append((uid, gid))
        if uid != -1 and not may_give_away:
            raise OSError(errno.EPERM, os.strerror(errno.EPERM))
        for index, value in ((stat.ST_UID, uid), (stat.ST_GID, gid)):
            if value != -1:
                saved_ids[index] = value

    monkeypatch.setattr(archive, "existing_regular_file", foreign_file)
    monkeypatch.setattr(archive, "_overflow_id", lambda _kind: None)
    monkeypatch.setattr(os, "fstat", lambda fd: with_ids(real_fstat(fd), saved_ids))
    monkeypatch.setattr(os, "fchown", fchown)
    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)
    monkeypatch.undo()

    if may_give_away:
        assert chowns == [(owner, group)]
        assert saved_ids == {stat.ST_UID: owner, stat.ST_GID: group}
    else:
        # Only the group is set by the second call; the owner stays the saver.
        assert chowns == [(owner, group), (-1, group)]
        assert saved_ids == {stat.ST_UID: created.st_uid, stat.ST_GID: group}
    # The file has its old group, so the group keeps its access.
    assert stat.S_IMODE(path.stat().st_mode) == 0o660
    assert load_project(path).project.name == "Bracket T0 rev B"


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners only")
def test_save_keeps_a_group_the_process_is_a_member_of(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that os.chown exists
        return
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    other_groups = [gid for gid in os.getgroups() if gid != path.stat().st_gid]
    if not other_groups:
        pytest.skip("the process is a member of only one group")
    os.chown(path, -1, other_groups[0])
    path.chmod(0o660)

    save_project(project, path, files)

    status = path.stat()
    assert status.st_gid == other_groups[0]
    assert stat.S_IMODE(status.st_mode) == 0o660


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners and file modes only")
@pytest.mark.parametrize(
    ("owner_refused", "mode_refused"),
    [
        (errno.EPERM, errno.EPERM),
        (errno.ENOTSUP, errno.ENOTSUP),
        # Linux: the owner or group has no mapping in the process's user namespace.
        (errno.EINVAL, errno.EPERM),
        # Any other owner error is skipped too, e.g. a FUSE file system without chown.
        (errno.ENOSYS, errno.EPERM),
        (errno.EIO, errno.EACCES),
    ],
)
def test_save_goes_on_when_owner_and_mode_cannot_be_set(
    tmp_path: Path,
    project: Project,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    owner_refused: int,
    mode_refused: int,
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    os.chmod(path, 0o600)
    created = os.stat(path)
    calls: list[str] = []

    def refuse(name: str, refused: int) -> Any:
        def call(*_args: object) -> None:
            calls.append(name)
            raise OSError(refused, os.strerror(refused))

        return call

    def foreign_owner(fd: int) -> os.stat_result:
        # Pretend the temporary file got another owner, so the save tries to change it.
        values = list(real_fstat(fd))
        values[stat.ST_UID] = created.st_uid + 1
        values[stat.ST_GID] = created.st_gid + 1
        return os.stat_result(values)

    real_fstat = os.fstat
    monkeypatch.setattr(os, "fstat", foreign_owner)
    monkeypatch.setattr(os, "fchown", refuse("fchown", owner_refused))
    monkeypatch.setattr(os, "fchmod", refuse("fchmod", mode_refused))
    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)
    monkeypatch.undo()

    assert calls == ["fchown", "fchown", "fchmod"]
    assert load_project(path).project.name == "Bracket T0 rev B"
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners and file modes only")
@pytest.mark.parametrize(
    ("old_mode", "new_mode"),
    [
        (0o660, 0o600),
        (0o640, 0o600),
        (0o664, 0o644),
        (0o775, 0o755),
        # Nothing to take away: the group had no more than others, or no access at all.
        (0o600, 0o600),
        (0o666, 0o666),
        (0o604, 0o604),
    ],
    ids=lambda mode: f"{mode:o}",
)
def test_save_gives_a_group_it_could_not_keep_no_more_than_others_had(
    tmp_path: Path,
    project: Project,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    old_mode: int,
    new_mode: int,
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    os.chmod(path, old_mode)
    created = os.stat(path)
    real_fstat = os.fstat
    chowns: list[tuple[int, ...]] = []

    def other_group(fd: int) -> os.stat_result:
        # The temporary file has the right owner but another group.
        values = list(real_fstat(fd))
        values[stat.ST_GID] = created.st_gid + 1
        return os.stat_result(values)

    def refused(*args: int) -> None:
        chowns.append(args[1:])
        raise OSError(errno.EPERM, os.strerror(errno.EPERM))

    monkeypatch.setattr(os, "fstat", other_group)
    monkeypatch.setattr(os, "fchown", refused)
    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)
    monkeypatch.undo()

    # The first call already set only the group, so a refusal is not retried.
    assert chowns == [(created.st_uid, created.st_gid)]
    assert stat.S_IMODE(path.stat().st_mode) == new_mode
    assert load_project(path).project.name == "Bracket T0 rev B"


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners and file modes only")
def test_save_does_not_copy_an_unmapped_owner_shown_as_the_overflow_id(
    tmp_path: Path,
    project: Project,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # In a user namespace an unmapped owner shows as the overflow ID; where that ID is
    # mapped (rootless containers), copying it would give the file to that ID.
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    os.chmod(path, 0o640)
    created = os.stat(path)
    real_fstat = os.fstat
    chowns: list[tuple[int, ...]] = []

    def saver_owned(fd: int) -> os.stat_result:
        # The temporary file belongs to the saver, not to the overflow ID.
        values = list(real_fstat(fd))
        values[stat.ST_UID] = created.st_uid + 1
        values[stat.ST_GID] = created.st_gid + 1
        return os.stat_result(values)

    def overflow(kind: str) -> int:
        return created.st_uid if kind == "uid" else created.st_gid

    monkeypatch.setattr(archive, "_overflow_id", overflow)
    monkeypatch.setattr(os, "fstat", saver_owned)
    monkeypatch.setattr(os, "fchown", lambda *args: chowns.append(args[1:]))
    save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)
    monkeypatch.undo()

    assert chowns == []
    # The old group is unknown, so the saver's group gets no more than others had.
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_project(path).project.name == "Bracket T0 rev B"


@pytest.mark.skipif(sys.platform != "linux", reason="Linux user namespaces")
def test_overflow_id_reads_the_user_namespace_of_the_process() -> None:
    with open("/proc/self/uid_map", encoding="ascii") as uid_map:
        outside = tuple(uid_map.read().split()) == ("0", "0", "4294967295")
    if outside:
        assert archive._overflow_id("uid") is None
    else:
        with open("/proc/sys/kernel/overflowuid", encoding="ascii") as overflowuid:
            assert archive._overflow_id("uid") == int(overflowuid.read())


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
# Every owner error is skipped, but from fchmod only refusals are; EIO or EINVAL stops the save.
@pytest.mark.parametrize("broken_errno", [errno.EIO, errno.EINVAL])
def test_save_does_not_hide_other_errors_when_setting_the_mode(
    tmp_path: Path,
    project: Project,
    files: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    broken_errno: int,
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)

    def broken(*_args: object) -> None:
        raise OSError(broken_errno, os.strerror(broken_errno))

    monkeypatch.setattr(os, "fchmod", broken)
    with pytest.raises(OSError, match=re.escape(os.strerror(broken_errno))) as raised:
        save_project(project, path, files)
    monkeypatch.undo()

    assert raised.value.errno == broken_errno
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


@pytest.mark.skipif(os.name != "nt", reason="Windows read-only flag")
def test_save_over_a_read_only_file_is_refused_on_windows(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    before = path.read_bytes()
    path.chmod(stat.S_IREAD)
    try:
        with pytest.raises(PermissionError):
            save_project(project.model_copy(update={"name": "Bracket T0 rev B"}), path, files)
        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_save_never_touches_the_process_umask(
    tmp_path: Path, project: Project, files: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(_mask: int) -> int:
        raise AssertionError("os.umask is process-wide; saving a project must not call it")

    monkeypatch.setattr(os, "umask", forbidden)
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    assert path.is_file()


def test_timestamps_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="timezone"):
        Project(name="Naive", created_at=datetime(2027, 1, 1), modified_at=MODIFIED_AT)


# --- save-side validation ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["report.pdf", "input/", "other/file.bin", "project.json"])
def test_save_rejects_files_outside_data_directories(
    tmp_path: Path, project: Project, files: dict[str, bytes], name: str
) -> None:
    with pytest.raises(ValueError, match="must be a file under"):
        save_project(project, tmp_path / "p.mrcast", {**files, name: b"x"})


@pytest.mark.parametrize(
    "name", ["/input/a.stl", "input/../../evil.stl", "cad/./a.step", "input\\a.stl", "C:/a.stl"]
)
def test_save_rejects_unsafe_file_names(
    tmp_path: Path, project: Project, files: dict[str, bytes], name: str
) -> None:
    with pytest.raises(UnsafeArchiveError):
        save_project(project, tmp_path / "p.mrcast", {**files, name: b"x"})
    assert not any(tmp_path.iterdir())


def test_save_requires_the_casting_model_file(tmp_path: Path, project: Project) -> None:
    with pytest.raises(ValueError, match=r"input/bracket\.stl.*missing"):
        save_project(project, tmp_path / "p.mrcast", {"cad/riser_1.step": STEP_BYTES})


def test_save_rejects_an_old_schema_version(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    old = project.model_copy(update={"schema_version": 0})
    with pytest.raises(ValueError, match=f"schema version {CURRENT_SCHEMA_VERSION}"):
        save_project(old, tmp_path / "p.mrcast", files)


@pytest.mark.parametrize("path", ["cad/part.stl", "input/", "input/../x.stl"])
def test_casting_model_path_must_be_a_safe_file_under_input(path: str) -> None:
    with pytest.raises(ValueError, match=r"casting model path|path component"):
        CastingModelRef(path=path, original_units="mm", scale_to_m=1.0e-3)


def test_casting_model_scale_must_be_positive() -> None:
    with pytest.raises(ValueError, match="greater than 0"):
        CastingModelRef(path="input/a.stl", original_units="mm", scale_to_m=0.0)


# --- zip slip ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "../evil.txt",
        "input/../../evil.txt",
        "/etc/passwd",
        "C:/Windows/evil.dll",
        "input\\..\\..\\evil.txt",
        "input//double.stl",
    ],
)
def test_load_rejects_zip_slip_entries(tmp_path: Path, name: str) -> None:
    path = _write_zip(tmp_path / "evil.mrcast", _valid_entries(**{name: b"payload"}))

    with pytest.raises(UnsafeArchiveError, match="archive entry"):
        load_project(path)


# --- size cap ---------------------------------------------------------------------------


def test_load_rejects_archives_over_the_size_limit(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)

    with pytest.raises(ArchiveTooLargeError, match="over the limit of 100 bytes"):
        load_project(path, max_uncompressed_bytes=100)


def test_declared_size_error_carries_the_declared_size_and_the_limit(tmp_path: Path) -> None:
    entries = _valid_entries(**{"cad/a.step": b"x" * 1_000})
    path = _write_zip(tmp_path / "big.mrcast", entries)
    declared_bytes = sum(len(content) for content in entries.values())

    with pytest.raises(ArchiveTooLargeError) as caught:
        load_project(path, max_uncompressed_bytes=500)

    assert caught.value.size_bytes == declared_bytes
    assert caught.value.limit_bytes == 500
    with pytest.raises(ArchiveTooLargeError) as caught_bytes:
        load_project_bytes(path.read_bytes(), name=path, max_uncompressed_bytes=500)
    assert caught_bytes.value.size_bytes == declared_bytes
    assert caught_bytes.value.limit_bytes == 500


def test_load_size_limit_catches_highly_compressible_content(tmp_path: Path) -> None:
    bomb = b"\0" * 1_000_000
    path = _write_zip(tmp_path / "bomb.mrcast", _valid_entries(**{"cad/bomb.step": bomb}))
    assert path.stat().st_size < 10_000

    with pytest.raises(ArchiveTooLargeError):
        load_project(path, max_uncompressed_bytes=500_000)


def test_save_rejects_content_over_the_size_limit(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    with pytest.raises(ArchiveTooLargeError, match="over the limit"):
        save_project(project, tmp_path / "p.mrcast", files, max_uncompressed_bytes=100)
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("limit", [0, -1])
def test_save_rejects_a_non_positive_size_limit(
    tmp_path: Path, project: Project, files: dict[str, bytes], limit: int
) -> None:
    with pytest.raises(ValueError, match="max_uncompressed_bytes must be positive"):
        save_project(project, tmp_path / "p.mrcast", files, max_uncompressed_bytes=limit)
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("limit", [0, -1])
def test_load_rejects_a_non_positive_size_limit_before_reading(tmp_path: Path, limit: int) -> None:
    # The file does not exist and the bytes are no archive: the limit is checked first.
    with pytest.raises(ValueError, match="max_uncompressed_bytes must be positive"):
        load_project(tmp_path / "missing.mrcast", max_uncompressed_bytes=limit)
    with pytest.raises(ValueError, match="max_uncompressed_bytes must be positive"):
        load_project_bytes(b"", name="empty.mrcast", max_uncompressed_bytes=limit)


# --- corrupted files --------------------------------------------------------------------


def test_load_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_project(tmp_path / "missing.mrcast")


def test_load_rejects_a_file_that_is_not_a_zip(tmp_path: Path) -> None:
    path = tmp_path / "not-a-zip.mrcast"
    path.write_bytes(b"solid cube\nendsolid cube\n")

    with pytest.raises(CorruptedProjectError, match=r"not a valid \.mrcast project file"):
        load_project(path)


def test_load_rejects_a_truncated_archive(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])

    with pytest.raises(CorruptedProjectError, match=r"not a valid \.mrcast project file"):
        load_project(path)


def test_load_rejects_an_entry_with_a_bad_checksum(tmp_path: Path) -> None:
    payload = b"MARKER" + b"x" * 64
    path = _write_zip(
        tmp_path / "crc.mrcast", _valid_entries(**{"cad/a.step": payload}), stored=True
    )
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"MARKER", b"MARKEX", 1))

    with pytest.raises(CorruptedProjectError, match=r"cannot read archive entry 'cad/a\.step'"):
        load_project(path)


@pytest.mark.parametrize("missing", ["project.json", "provenance.json"])
def test_load_reports_a_missing_document(tmp_path: Path, missing: str) -> None:
    entries = _valid_entries()
    del entries[missing]
    path = _write_zip(tmp_path / "p.mrcast", entries)

    with pytest.raises(CorruptedProjectError, match=f"{missing} is missing"):
        load_project(path)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"{not json", "project.json is not valid JSON"),
        (b"\xff\xfe\x00", "project.json is not valid UTF-8"),
        (b"[1, 2, 3]", "project.json must contain a JSON object"),
        (b'{"name": "x"}', "project.json has no schema_version"),
        (_project_json(schema_version="1"), "must be a non-negative integer, got '1'"),
        (_project_json(schema_version=True), "must be a non-negative integer, got True"),
        (_project_json(schema_version=-1), "must be a non-negative integer, got -1"),
        (_project_json(name=""), "project.json does not match the expected schema"),
        (_project_json(units="imperial"), "project.json does not match the expected schema"),
        (_project_json(unknown_field=1), "project.json does not match the expected schema"),
    ],
)
def test_load_reports_a_damaged_project_json(tmp_path: Path, content: bytes, message: str) -> None:
    path = _write_zip(tmp_path / "p.mrcast", _valid_entries(**{"project.json": content}))

    with pytest.raises(CorruptedProjectError, match=message):
        load_project(path)


def test_load_reports_a_damaged_provenance_json(tmp_path: Path) -> None:
    entries = _valid_entries(**{"provenance.json": b'{"steps": "not a list"}'})
    path = _write_zip(tmp_path / "p.mrcast", entries)

    with pytest.raises(CorruptedProjectError, match=r"provenance\.json does not match"):
        load_project(path)


DEEP_NESTING = 900
"""Nesting depth that ``json.loads`` parses but ``copy.deepcopy`` cannot copy."""
DEEPLY_NESTED_LIST = b"[" * DEEP_NESTING + b"]" * DEEP_NESTING


@pytest.mark.parametrize("schema_version", [1, 2])
@pytest.mark.parametrize("nested_in", ["project.json", "provenance.json"])
def test_load_reports_deeply_nested_json_in_an_old_schema_as_damaged(
    tmp_path: Path, schema_version: int, nested_in: str
) -> None:
    # json.loads accepts this depth; only the migration of an old schema copies it.
    json.loads(DEEPLY_NESTED_LIST)
    project_json = _project_json(schema_version=schema_version)
    provenance_json = b"{}"
    if nested_in == "project.json":
        project_json = project_json[:-1] + b', "x": ' + DEEPLY_NESTED_LIST + b"}"
    else:
        provenance_json = b'{"x": ' + DEEPLY_NESTED_LIST + b"}"
    entries = {"project.json": project_json, "provenance.json": provenance_json}
    path = _write_zip(tmp_path / "p.mrcast", entries)

    message = rf" is damaged: {re.escape(nested_in)} is nested too deeply$"
    with pytest.raises(CorruptedProjectError, match=re.escape(str(path)) + message):
        load_project(path)
    with pytest.raises(CorruptedProjectError, match=r"^p\.mrcast" + message):
        load_project_bytes(path.read_bytes(), name="p.mrcast")


def test_load_reports_a_missing_casting_model_file(tmp_path: Path) -> None:
    casting_model = {"path": "input/a.stl", "original_units": "mm", "scale_to_m": 1.0e-3}
    entries = _valid_entries(**{"project.json": _project_json(casting_model=casting_model)})
    path = _write_zip(tmp_path / "p.mrcast", entries)

    with pytest.raises(CorruptedProjectError, match=r"'input/a\.stl'.*is missing"):
        load_project(path)


def test_load_rejects_unexpected_entries(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "p.mrcast", _valid_entries(**{"secrets.txt": b"x"}))

    with pytest.raises(CorruptedProjectError, match=r"unexpected archive entry 'secrets\.txt'"):
        load_project(path)


def test_load_reports_a_newer_schema_even_with_unknown_entries(tmp_path: Path) -> None:
    entries = _valid_entries(
        **{
            "project.json": _project_json(schema_version=CURRENT_SCHEMA_VERSION + 1),
            "extra.bin": b"x",
        }
    )
    path = _write_zip(tmp_path / "p.mrcast", entries)

    with pytest.raises(
        NewerSchemaVersionError, match=f"supports up to version {CURRENT_SCHEMA_VERSION}"
    ):
        load_project(path)
    assert issubclass(NewerSchemaVersionError, UnsupportedSchemaVersionError)


def test_load_still_rejects_unknown_entries_for_the_current_schema(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "p.mrcast", _valid_entries(**{"extra.bin": b"x"}))

    with pytest.raises(CorruptedProjectError, match=r"unexpected archive entry 'extra\.bin'"):
        load_project(path)


def test_load_rejects_unsafe_names_for_a_newer_schema(tmp_path: Path) -> None:
    entries = _valid_entries(
        **{
            "project.json": _project_json(schema_version=CURRENT_SCHEMA_VERSION + 1),
            "../evil": b"x",
        }
    )
    path = _write_zip(tmp_path / "p.mrcast", entries)

    with pytest.raises(UnsafeArchiveError, match="archive entry"):
        load_project(path)


def test_load_rejects_duplicate_entries(tmp_path: Path) -> None:
    path = tmp_path / "p.mrcast"
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in _valid_entries(**{"cad/a.step": b"1"}).items():
            archive.writestr(name, content)
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("cad/a.step", b"2")

    with pytest.raises(CorruptedProjectError, match=r"duplicate archive entry 'cad/a\.step'"):
        load_project(path)


def test_load_ignores_directory_entries(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "p.mrcast", _valid_entries(**{"input/": b"", "cad/": b""}))

    assert dict(load_project(path).files) == {}


def test_every_load_error_is_a_project_file_error() -> None:
    for error in (CorruptedProjectError, UnsafeArchiveError, ArchiveTooLargeError):
        assert issubclass(error, ProjectFileError)


def test_cad_files_lists_only_files_under_cad(
    tmp_path: Path, project: Project, files: dict[str, bytes]
) -> None:
    path = tmp_path / "p.mrcast"
    save_project(project, path, {**files, "cad/a.step": STEP_BYTES})

    loaded = load_project(path)

    assert loaded.cad_files == {"cad/a.step": STEP_BYTES, "cad/riser_1.step": STEP_BYTES}
    assert list(loaded.cad_files) == ["cad/a.step", "cad/riser_1.step"]


@pytest.mark.parametrize("name", ["cad/a.step", "cad/sub/a.stp"])
def test_validate_cad_file_name_accepts_files_under_cad(name: str) -> None:
    validate_cad_file_name(name)


@pytest.mark.parametrize("name", ["cad/", "input/a.step", "results/a.step", "a.step"])
def test_validate_cad_file_name_rejects_other_paths(name: str) -> None:
    with pytest.raises(ValueError, match="must be a file under 'cad/'"):
        validate_cad_file_name(name)


@pytest.mark.parametrize("name", ["cad/../a.step", "cad\\a.step", "/cad/a.step", ""])
def test_validate_cad_file_name_rejects_unsafe_paths(name: str) -> None:
    with pytest.raises(UnsafeArchiveError):
        validate_cad_file_name(name)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
@pytest.mark.parametrize("through_link", [False, True])
def test_save_refuses_to_replace_a_file_that_is_not_regular(
    tmp_path: Path, project: Project, files: dict[str, bytes], through_link: bool
) -> None:
    # Issue #2574. The pipe stands for a device: never try this with a real one, because a save
    # that replaces it breaks the machine.
    folder = tmp_path / "target"
    folder.mkdir()
    pipe = folder / "bracket.mrcast"
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    path = pipe
    if through_link:
        path = tmp_path / "link.mrcast"
        path.symlink_to(pipe)
    with pytest.raises(OSError, match=r"cannot save the project: .*not a regular file") as caught:
        save_project(project, path, files)
    assert caught.value.errno == errno.EINVAL
    assert caught.value.filename == str(path)
    assert pipe.is_fifo()
    assert list(folder.iterdir()) == [pipe]


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_a_device_is_not_a_file_to_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    # Windows has devices such as NUL but no FIFO, so the status is simulated.
    device = tmp_path / "device"
    device.write_bytes(b"")
    status = list(os.stat(device))
    status[stat.ST_MODE] = stat.S_IFCHR | 0o666
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", platform)
        patch.setattr(os, "stat", lambda _path: os.stat_result(status))
        with pytest.raises(OSError, match="not a regular file") as caught:
            archive.existing_regular_file(device)
    assert caught.value.errno == errno.EINVAL
    assert caught.value.filename == str(device)
