"""Reading and writing ``.mrcast`` project files.

A ``.mrcast`` file is a ZIP archive with this layout::

    project.json      Project model (see :class:`~mrfoundry.project.models.Project`)
    provenance.json   Provenance model (see :class:`~mrfoundry.project.models.Provenance`)
    input/...         The imported casting model file
    cad/...           Exported solids
    results/...       Analysis results, e.g. a distance field (written by mrf-workflow) or
                      the voxel labels of the feeding zones (see feeding_zones.py)

The archive is read fully into memory and never extracted to disk by this
module. Entry names are still checked against zip slip, so a caller that writes
the files out later cannot be tricked into writing outside its directory.
"""

import contextlib
import errno
import functools
import io
import json
import lzma
import math
import os
import stat
import struct
import sys
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, NoReturn

from pydantic import ValidationError

from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.project.errors import (
    ArchiveTooLargeError,
    CorruptedProjectError,
    NewerSchemaVersionError,
    UnsafeArchiveError,
    UnsupportedSchemaVersionError,
)
from mrfoundry.project.migrations import DEFAULT_MIGRATIONS, MigrationRegistry, RawDocuments
from mrfoundry.project.models import CURRENT_SCHEMA_VERSION, Project, Provenance
from mrfoundry.project.paths import (
    CAD_DIR,
    DATA_DIRS,
    PROJECT_JSON,
    PROVENANCE_JSON,
    validate_data_file_name,
    validate_member_name,
    validate_member_names_distinct_case,
    validate_member_names_file_or_folder,
)

DEFAULT_MAX_UNCOMPRESSED_BYTES = 2 * 1024**3
"""Default cap on the total uncompressed size of an archive (2 GiB).

A software safety limit against ZIP bombs, not a physical constant. Callers can
pass a different ``max_uncompressed_bytes``.
"""

_READ_CHUNK_BYTES = 1024**2
_FIXED_ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)
"""Entry timestamp written to every entry so that saving is reproducible."""
_ZIP_CREATE_SYSTEM_UNIX = 3
"""ZIP "version made by" host system written to every entry.

The stdlib picks it from ``sys.platform`` (0 on Windows, 3 elsewhere), which would make
the saved bytes differ between operating systems. It is fixed to 3 (Unix) because
``external_attr`` stores a Unix mode in its high 16 bits, and readers only interpret
those bits as a mode when the creator system is Unix.
"""

# Most file systems limit one name to 255 bytes (ext4, APFS, XFS) or 255 UTF-16 units (NTFS);
# a name never has fewer UTF-8 bytes than UTF-16 units, so 255 UTF-8 bytes fits both.
_MAX_NAME_BYTES = 255
_TEMP_RANDOM_BYTES = 16  # ``create_temp_file`` puts 16 hex digits between prefix and suffix
_TEMP_SUFFIX = ".tmp"
_PERMISSION_BITS = 0o777
"""Mode bits copied from an existing project file: read, write and execute for all three
classes. Set-user-ID, set-group-ID and sticky bits are not copied."""
_MODE_REFUSED_ERRNOS = frozenset({errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP})
"""Errors of ``os.fchmod`` after which a save goes on without the change: the process may
not make it, or the file system cannot store it. Any ``os.fchown`` error is skipped (see
:func:`keep_owner_and_mode`)."""
_IDENTITY_ID_MAP = ("0", "0", "4294967295")
"""Content of ``/proc/self/uid_map`` (and ``gid_map``) outside a user namespace: all 2**32
IDs mapped to themselves, as described in the Linux ``user_namespaces(7)`` manual page."""


def _temp_prefix(target_name: str) -> str:
    """Return the prefix of the temporary file for ``target_name``, cut to fit one name.

    The temporary name is ``"." + name + "." + 16 hex digits + ".tmp"``, 22 bytes longer
    than ``target_name``, so a target name near the limit would make it too long (#893).
    The copied name is cut at whole characters until the full temporary name is at most
    255 bytes in the file-system encoding; the random part and the suffix stay.
    """
    budget = _MAX_NAME_BYTES - _TEMP_RANDOM_BYTES - len(_TEMP_SUFFIX) - len("..")
    name = target_name
    while len(os.fsencode(name)) > budget:
        name = name[:-1]
    return f".{name}."


@dataclass(frozen=True)
class LoadedProject:
    """Everything read from a ``.mrcast`` file."""

    project: Project
    provenance: Provenance
    files: Mapping[str, bytes] = field(default_factory=dict)
    """Data files by archive path, e.g. ``{"input/part.stl": b"..."}``."""
    stored_schema_version: int = CURRENT_SCHEMA_VERSION
    """The schema version read from the file, before any migration.

    ``project.schema_version`` is always the current version after loading, because an
    older file is migrated; this keeps the version the file itself declares. A project
    built in memory has the current version.
    """

    @property
    def cad_files(self) -> dict[str, bytes]:
        """The files under ``cad/`` by archive path, sorted by path."""
        return {name: self.files[name] for name in sorted(self.files) if name.startswith(CAD_DIR)}


def save_project(
    project: Project,
    path: str | os.PathLike[str],
    files: Mapping[str, bytes],
    *,
    provenance: Provenance | None = None,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
) -> None:
    """Write ``project`` and its data ``files`` to a ``.mrcast`` file at ``path``.

    ``files`` maps archive paths under ``input/``, ``cad/`` or ``results/`` to their
    content.
    The file is written to a temporary file next to ``path`` (next to the file it
    points to, if ``path`` is a symbolic link) and then moved into place, so an
    existing project is never left half-written. The output is byte-for-byte
    reproducible for the same input.

    File mode on POSIX: a new file gets ``0o666`` masked by the umask and the owner and
    group of the process. Saving over an existing regular file (for a symbolic link, the
    file it points to) keeps that file's permission bits, ``0o777`` of its mode, so a
    private (``0o600``) or group-shared (``0o660``) project stays so; set-user-ID,
    set-group-ID and sticky bits are not copied. Its owner and group are kept as far as
    the process may set them: a non-root process keeps the group if it is a member of it,
    and root keeps both. If the group is not kept, the new group gets no more than the
    old bits for others (``0o660`` becomes ``0o600``). Keeping the owner and group never
    stops a save: any error from setting them (for example ``EPERM``, ``EINVAL`` for an
    ID the process's Linux user namespace cannot map, or ``ENOSYS`` from a FUSE file
    system) leaves them as created,
    and an unmapped owner or group shown as the overflow ID is not copied. Where the
    process or the file system refuses to set the mode, the save still succeeds with the
    mode it was created with; any other error from setting the mode (for example ``EIO``)
    stops the save. A read-only
    project (``0o444``) is replaced like any other file and stays read-only: the save
    succeeds, because replacing a file needs write access to its folder, not to the file.

    On Windows no mode or owner is copied, and saving over a read-only project raises
    :class:`PermissionError`, because Windows refuses to replace a read-only file; the
    temporary file is removed.

    Raises:
        ValueError: The project schema version is not the current one, a file
            path is outside ``input/``, ``cad/`` and ``results/``, or the casting
            model file or a results file of a stored analysis is missing from
            ``files``, or ``max_uncompressed_bytes`` is zero or negative.
        UnsafeArchiveError: A file path is unsafe (absolute, ``..`` and so on), or
            two file paths differ only in letter case, in Unicode normalization or in
            trailing dots or spaces, or a file path is also a folder of another file
            path (``input/a.stl`` and ``input/a.stl/b.stl``), compared the same way.
        ArchiveTooLargeError: The total uncompressed size exceeds
            ``max_uncompressed_bytes``.
        IsADirectoryError: ``path`` is an existing directory, or a symbolic link to
            one. Raised before any temporary file is created; its ``filename`` is
            ``path``.
        FileNotFoundError: The folder the saved file goes in (the folder of
            ``path``, or of its link target) does not exist. Raised before any
            temporary file is created; its ``filename`` is ``path``.
        NotADirectoryError: That folder is not a directory, or a part of its path
            is not. Raised before any temporary file is created; its ``filename``
            is ``path``.
        PermissionError: The process may not create the temporary file in that folder.
            Its ``filename`` is ``path``.
        OSError: The temporary file cannot be created for another reason, or
            ``path`` itself, or that folder, is a symbolic link that loops
            (``errno.ELOOP``, raised before any temporary file is created); the
            ``filename`` is ``path``. Or ``path`` is a device, a named pipe or a socket
            (``errno.EINVAL``, raised before any temporary file is created): it is never
            replaced. Or the temporary file cannot be written, synced
            or moved into place, for example because the disk is full
            (``errno.ENOSPC``): the error keeps its class and ``errno``, its
            ``filename`` is ``path`` and it does not name the temporary file, which
            is removed if the system allows it. An error without an ``errno`` (never
            one from the system) names ``path`` in its text only.
    """
    _check_size_limit(max_uncompressed_bytes)
    if project.schema_version != CURRENT_SCHEMA_VERSION:
        msg = (
            f"can only save projects with schema version {CURRENT_SCHEMA_VERSION}, "
            f"got {project.schema_version}"
        )
        raise ValueError(msg)
    for name in files:
        validate_data_file_name(name)
    validate_member_names_distinct_case(files)
    validate_member_names_file_or_folder(files)
    if project.casting_model is not None and project.casting_model.path not in files:
        msg = f"casting model file {project.casting_model.path!r} is missing from files"
        raise ValueError(msg)
    for name in _missing_results_files(project, files):
        msg = f"results file {name!r} of a stored analysis is missing from files"
        raise ValueError(msg)

    entries: dict[str, bytes] = {
        PROJECT_JSON: _to_json_bytes(project),
        PROVENANCE_JSON: _to_json_bytes(provenance if provenance is not None else Provenance()),
    }
    entries.update(sorted(files.items()))
    total_bytes = sum(len(content) for content in entries.values())
    if total_bytes > max_uncompressed_bytes:
        msg = (
            f"project content is {total_bytes} bytes uncompressed, "
            f"over the limit of {max_uncompressed_bytes} bytes"
        )
        raise ArchiveTooLargeError(msg, size_bytes=total_bytes, limit_bytes=max_uncompressed_bytes)

    _reject_directory(Path(path))
    target = _resolve_save_target(path)
    _check_save_folder(target.parent, path)
    try:
        existing = existing_regular_file(target)
    except OSError as error:
        raise _save_write_error(error, os.fspath(target), path) from error
    fd, tmp_name = _create_save_temp_file(target, path)
    try:
        with os.fdopen(fd, "wb") as handle:
            if existing is not None:
                # Set on the open descriptor, so a read-only mode does not stop the write.
                keep_owner_and_mode(handle.fileno(), existing)
            with zipfile.ZipFile(handle, "w") as archive:
                for name, content in entries.items():
                    info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_DATE_TIME)
                    info.create_system = _ZIP_CREATE_SYSTEM_UNIX
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o644 << 16
                    archive.writestr(info, content)
            # The bytes must be on disk before the rename makes them the project file.
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException as error:
        # A failed removal must not hide the error that stopped the save.
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        if isinstance(error, OSError):
            raise _save_write_error(error, tmp_name, path) from error
        raise


def load_project(
    path: str | os.PathLike[str],
    *,
    migrations: MigrationRegistry = DEFAULT_MIGRATIONS,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
) -> LoadedProject:
    """Read a ``.mrcast`` file, migrating it to the current schema if needed.

    Raises:
        ValueError: ``max_uncompressed_bytes`` is zero or negative.
        FileNotFoundError: ``path`` does not exist.
        IsADirectoryError: ``path`` is a directory; its ``filename`` is ``path``.
        OSError: The file cannot be opened (for example :class:`PermissionError`) or read
            (for example ``errno.EIO`` from a disk or a network share); its ``filename``
            is ``path``. The file itself may be intact.
        CorruptedProjectError: The file is not a ZIP archive, an entry is
            damaged, a required entry is missing, or the JSON is invalid.
        UnsafeArchiveError: An entry name could escape the project (zip slip), or
            an entry name is unsafe in another way, such as a file that another entry
            uses as a folder (``input/a.stl`` and ``input/a.stl/b.stl``).
        ArchiveTooLargeError: The archive expands beyond ``max_uncompressed_bytes``.
        UnsupportedSchemaVersionError: The schema version has no migration path, or
            (as its subclass ``NewerSchemaVersionError``) is newer than this version of
            mrFOUNDRY supports.
    """
    _check_size_limit(max_uncompressed_bytes)
    source = Path(path)
    _reject_directory(source)
    with open(os.fspath(source), "rb") as handle:
        file = _ProjectFile(handle)
        try:
            return _load(file, source, migrations, max_uncompressed_bytes)
        except (OSError, CorruptedProjectError):
            error = file.error
            if error is None:
                raise
            # The file could not be read, which says nothing about its content.
            reason = error.strerror or str(error)
            raise OSError(error.errno, reason, str(source)) from error


def load_project_bytes(
    content: bytes,
    *,
    name: str | os.PathLike[str],
    migrations: MigrationRegistry = DEFAULT_MIGRATIONS,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
) -> LoadedProject:
    """Read a ``.mrcast`` archive that is already in memory (see :func:`load_project`).

    ``name`` stands for the file in error messages. Lets a caller hash and load the same
    bytes of a file that another program may replace at any time.
    """
    _check_size_limit(max_uncompressed_bytes)
    return _load(io.BytesIO(content), Path(name), migrations, max_uncompressed_bytes)


class _ProjectFile:
    """An open project file for ``zipfile`` that remembers an error of the file itself.

    The stdlib reports some read errors as a damaged archive, and an :class:`OSError` can
    also come from damaged data (a header offset that leads to a negative position, bad
    bz2 data). ``error`` is set only when the operating system failed to read the file.
    """

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self.error: OSError | None = None

    def read(self, size: int = -1) -> bytes:
        try:
            return self._handle.read(size)
        except OSError as error:
            self.error = error
            raise

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        try:
            return self._handle.seek(offset, whence)
        except OSError as error:
            # EINVAL: the position is invalid, because the file is too short or an offset
            # in it is damaged. No errno: the file is not seekable, such as a pipe.
            if error.errno not in (None, errno.EINVAL):
                self.error = error
            raise

    def tell(self) -> int:
        try:
            return self._handle.tell()
        except OSError as error:
            if error.errno is not None:  # none: not seekable, as in ``seek``
                self.error = error
            raise

    def seekable(self) -> bool:
        return self._handle.seekable()


def _reject_directory(path: Path) -> None:
    """Raise :class:`IsADirectoryError` naming ``path`` if it is a directory.

    Checked up front so the error is the same on every platform (Windows reports a
    directory as ``PermissionError`` when opened) and, for a save, names the target
    instead of the temporary file next to it.
    """
    if path.is_dir():
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))


def _resolve_save_target(path: str | os.PathLike[str]) -> Path:
    """Return the file a save to ``path`` must replace, following symbolic links.

    ``os.replace`` replaces a symbolic link itself, so a save through a link would turn
    the link into a regular file and leave the linked project unchanged. Saving to the
    link's target instead keeps the link and updates the project it points to; a
    dangling link gets its target created. The temporary file then goes in the target's
    directory, so the rename stays on one file system and atomic.

    Raises:
        OSError: ``path`` is a symbolic link that loops (``errno.ELOOP``).
    """
    target = Path(os.path.realpath(path))
    if target.is_symlink():
        # ``realpath`` stops at a link loop and returns a path that is still a link.
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), os.fspath(path))
    return target


def existing_regular_file(target: Path) -> os.stat_result | None:
    """Return the status of ``target`` if a save over it must keep its owner and mode.

    Public, with :func:`keep_owner_and_mode`, so that other writers that replace a file
    through a temporary one (the report export of ``mrf-app`` and the STEP export of
    ``mrf-cad``) follow the same rule.

    ``None`` means the saved file keeps the owner, group and mode it was created with:
    ``target`` does not exist or is a folder, which the caller refuses itself, or the platform
    is Windows, where ``os.chmod`` only sets the read-only flag.

    Raises:
        OSError: ``target`` exists but is neither a regular file nor a folder
            (``errno.EINVAL``). Moving a file onto a device, a named pipe or a socket would
            replace it by a regular file; for a device such as ``/dev/null`` that breaks the
            machine (issue #2574). On POSIX also if its status cannot be read.
    """
    try:
        status = os.stat(target)
    except FileNotFoundError:
        return None
    except OSError:
        if sys.platform == "win32":
            return None
        raise
    if stat.S_ISDIR(status.st_mode):
        return None
    if not stat.S_ISREG(status.st_mode):
        raise OSError(
            errno.EINVAL,
            "the target is not a regular file but a device, a named pipe or a socket, which is "
            "never replaced",
            os.fspath(target),
        )
    return None if sys.platform == "win32" else status


def keep_owner_and_mode(fd: int, existing: os.stat_result) -> None:
    """Give the open file ``fd`` the owner, group and permission bits of ``existing``.

    Best effort. Keeping the owner and group never stops a save: any error from setting
    them leaves them as created, whether the process may not give the file away, the user
    namespace cannot map the ID (``EINVAL``), or the file system has no owners (for example
    ``ENOSYS`` from a FUSE file system). An owner or group the process's user namespace
    cannot map shows as the overflow ID (see :func:`_overflow_id`), which is not the real
    owner, so it is not copied. A mode the process may not set, or the file system cannot
    store, is left as created too; any other error from setting the mode propagates. The
    owner goes first, because changing it can clear mode bits.

    When the file does not end up with the group of ``existing``, its group bits are reduced
    to at most the bits ``existing`` has for others: to the group it has now, the old file
    gave no more than that.
    """
    if sys.platform == "win32":
        return
    uid = -1 if existing.st_uid == _overflow_id("uid") else existing.st_uid
    gid = -1 if existing.st_gid == _overflow_id("gid") else existing.st_gid
    current = os.fstat(fd)
    if uid not in (-1, current.st_uid) or gid not in (-1, current.st_gid):
        try:
            os.fchown(fd, uid, gid)
        except OSError:
            # Only root may give a file away; a member of the group may still set it. Retry
            # the group alone only if the failed call also tried to change the owner.
            if uid not in (-1, current.st_uid) and gid not in (-1, current.st_gid):
                with contextlib.suppress(OSError):
                    os.fchown(fd, -1, gid)
    mode = stat.S_IMODE(existing.st_mode) & _PERMISSION_BITS
    # An unmapped group (-1) is unknown, so the new file is not assumed to have it.
    if gid == -1 or os.fstat(fd).st_gid != gid:
        others_as_group = (mode & stat.S_IRWXO) << 3
        mode &= ~stat.S_IRWXG | others_as_group
    try:
        os.fchmod(fd, mode)
    except OSError as error:
        if error.errno not in _MODE_REFUSED_ERRNOS:
            raise


@functools.cache
def _overflow_id(kind: str) -> int | None:
    """Return the ID that ``stat`` shows for an unmapped ``kind`` (``"uid"`` or ``"gid"``).

    Inside a Linux user namespace, a file whose owner or group has no mapping shows as the
    overflow ID (usually 65534). Copying it would give the saved file to that ID instead of
    the real owner. ``None`` outside a user namespace (the identity map of all IDs), on
    other systems, or when ``/proc`` cannot be read: then every ID is the real one.
    """
    try:
        with open(f"/proc/self/{kind}_map", encoding="ascii") as id_map:
            if tuple(id_map.read().split()) == _IDENTITY_ID_MAP:
                return None
        with open(f"/proc/sys/kernel/overflow{kind}", encoding="ascii") as overflow:
            return int(overflow.read())
    except (OSError, ValueError):
        return None


def _check_save_folder(folder: Path, path: str | os.PathLike[str]) -> None:
    """Raise an :class:`OSError` naming ``path`` if ``folder`` cannot hold the saved file.

    ``folder`` is the directory the temporary file goes in. Checked before the temporary
    file is created, so the error names the target instead of that file. The check is not
    atomic: if the file system changes before the temporary file is created,
    :func:`_create_save_temp_file` reports it.

    Raises:
        FileNotFoundError: ``folder`` does not exist.
        NotADirectoryError: ``folder``, or a part of its path, is not a directory.
        OSError: ``folder`` cannot be read for another reason, such as a symbolic link
            loop; ``errno`` is the one ``os.stat`` reported.
    """
    try:
        info = os.stat(folder)
    except OSError as error:
        if error.errno == errno.ENOENT:
            reason = f"its folder {str(folder)!r} does not exist"
        elif error.errno == errno.ENOTDIR:
            reason = f"a part of its folder path {str(folder)!r} is not a directory"
        else:
            reason = f"its folder {str(folder)!r} cannot be used: {error.strerror}"
        # ``OSError`` with ``ENOENT`` or ``ENOTDIR`` creates the matching subclass.
        raise OSError(error.errno, f"cannot save the project: {reason}", os.fspath(path)) from error
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(
            errno.ENOTDIR,
            f"cannot save the project: its folder {str(folder)!r} is not a directory",
            os.fspath(path),
        )


def _create_save_temp_file(target: Path, path: str | os.PathLike[str]) -> tuple[int, str]:
    """Create the temporary file of a save to ``target`` and return ``(fd, name)``.

    Raises:
        OSError: The file cannot be created, for example because the process may not write
            to the folder (:class:`PermissionError`). The class and ``errno`` are those of
            the original error, but it names ``path``, the file the caller asked to save,
            instead of the temporary file, which does not exist.
    """
    folder = target.parent
    try:
        return create_temp_file(folder, prefix=_temp_prefix(target.name), suffix=_TEMP_SUFFIX)
    except OSError as error:
        # ``create_temp_file`` sets no ``strerror`` when it finds no free name.
        reason = error.strerror or str(error)
        msg = (
            f"cannot save the project: no file can be created in its folder {str(folder)!r}: "
            f"{reason}"
        )
        raise type(error)(error.errno, msg, os.fspath(path)) from error


def _save_write_error(error: OSError, tmp_name: str, path: str | os.PathLike[str]) -> OSError:
    """Return an error like ``error`` that names ``path`` instead of the temporary file.

    A failed write names no file and a failed ``os.replace`` names the temporary file, so
    neither says which project was not saved. The class and ``errno`` stay the same.
    """
    # An ``OSError`` raised with only a text has no ``strerror``.
    reason = (error.strerror or str(error)).replace(tmp_name, os.fspath(path))
    if error.errno is None:
        # With a ``filename``, ``OSError`` would print "[Errno None]" before the text.
        return type(error)(f"cannot save the project {os.fspath(path)}: {reason}")
    return type(error)(error.errno, f"cannot save the project: {reason}", os.fspath(path))


def _check_size_limit(max_uncompressed_bytes: int) -> None:
    """Raise :class:`ValueError` unless the size limit is a positive number of bytes."""
    if max_uncompressed_bytes <= 0:
        msg = f"max_uncompressed_bytes must be positive, got {max_uncompressed_bytes}"
        raise ValueError(msg)


def _load(
    archive_file: _ProjectFile | io.BytesIO,
    source: Path,
    migrations: MigrationRegistry,
    max_uncompressed_bytes: int,
) -> LoadedProject:
    try:
        with zipfile.ZipFile(archive_file) as archive:
            _check_entry_count(archive, source)
            entries = _read_entries(archive, source, max_uncompressed_bytes)
    except (zipfile.BadZipFile, NotImplementedError, UnicodeDecodeError) as exc:
        # The stdlib raises NotImplementedError for a ZIP version it does not know and
        # UnicodeDecodeError for an entry name that is not valid UTF-8 despite the flag.
        msg = f"{source} is not a valid .mrcast project file (damaged ZIP archive: {exc})"
        raise CorruptedProjectError(msg) from exc

    project_raw = _parse_json_object(entries, PROJECT_JSON, source)
    provenance_raw = _parse_json_object(entries, PROVENANCE_JSON, source)
    version = _schema_version(project_raw, source)
    if version != CURRENT_SCHEMA_VERSION:
        try:
            migrated = migrations.migrate(
                RawDocuments(project_raw, provenance_raw), version, CURRENT_SCHEMA_VERSION
            )
        except UnsupportedSchemaVersionError as exc:
            # The registry does not know the file; name it like every other load error
            # and keep the exact exception class a migration raised.
            msg = f"{source}: {exc}"
            raise type(exc)(msg) from exc
        except CorruptedProjectError as exc:
            # The migration names the damaged document; add the file like every other
            # load error.
            msg = f"{source} is damaged: {exc}"
            raise CorruptedProjectError(msg) from exc
        project_raw, provenance_raw = migrated.project, migrated.provenance

    project = _validate(Project, project_raw, PROJECT_JSON, source)
    provenance = _validate(Provenance, provenance_raw, PROVENANCE_JSON, source)
    files = {name: content for name, content in entries.items() if name.startswith(DATA_DIRS)}
    if project.casting_model is not None and project.casting_model.path not in files:
        msg = (
            f"{source} is damaged: casting model file {project.casting_model.path!r} "
            f"referenced in {PROJECT_JSON} is missing"
        )
        raise CorruptedProjectError(msg)
    for name in _missing_results_files(project, files):
        msg = (
            f"{source} is damaged: results file {name!r} of a stored analysis "
            f"referenced in {PROJECT_JSON} is missing"
        )
        raise CorruptedProjectError(msg)
    return LoadedProject(
        project=project, provenance=provenance, files=files, stored_schema_version=version
    )


_EOCD_SIGNATURE = b"PK\x05\x06"
_EOCD_SIZE = 22
_EOCD_MAX_COMMENT_BYTES = 0xFFFF
_EOCD_TOTAL_ENTRIES_OFFSET = 10
_ZIP64_ENTRY_COUNT_MARKER = 0xFFFF


def _check_entry_count(archive: zipfile.ZipFile, source: Path) -> None:
    """Raise if the stdlib read fewer central directory entries than the archive declares.

    A damaged length field in one entry (e.g. the file comment length) makes the stdlib
    stop reading the directory early and drop the later entries without an error. The
    end-of-central-directory record stores the real entry count, so a mismatch exposes it.
    """
    stream = archive.fp
    if stream is None:
        return
    stream.seek(0, io.SEEK_END)
    size = stream.tell()
    tail_size = min(size, _EOCD_SIZE + _EOCD_MAX_COMMENT_BYTES)
    stream.seek(size - tail_size)
    tail = stream.read(tail_size)
    position = tail.rfind(_EOCD_SIGNATURE)
    if position < 0 or position + _EOCD_SIZE > len(tail):
        return  # the stdlib already accepted the record; nothing to compare with
    (declared,) = struct.unpack_from("<H", tail, position + _EOCD_TOTAL_ENTRIES_OFFSET)
    if declared == _ZIP64_ENTRY_COUNT_MARKER:
        return  # ZIP64: the real count is in another record (mrFOUNDRY never writes it)
    found = len(archive.infolist())
    if declared != found:
        msg = (
            f"{source} is damaged: the end record declares {declared} archive entries, "
            f"but only {found} could be read from the central directory"
        )
        raise CorruptedProjectError(msg)


def _missing_results_files(project: Project, files: Mapping[str, bytes]) -> list[str]:
    referenced: list[str] = []
    for analysis in project.analyses:
        if analysis.results_file is not None:
            referenced.append(analysis.results_file)
        zones = analysis.feeding_zones
        if zones is not None and zones.results_file is not None:
            referenced.append(zones.results_file)
    return [name for name in referenced if name not in files]


def _to_json_bytes(model: Project | Provenance) -> bytes:
    return (model.model_dump_json(indent=2) + "\n").encode("utf-8")


@contextlib.contextmanager
def _naming_the_file(source: Path) -> Iterator[None]:
    """Add ``source`` to an :class:`UnsafeArchiveError` from an entry name check.

    The checks in ``paths.py`` know only the entry names; name the file like every
    other load error and keep the exception class.
    """
    try:
        yield
    except UnsafeArchiveError as exc:
        msg = f"{source}: {exc}"
        raise UnsafeArchiveError(msg) from exc


def _read_entries(
    archive: zipfile.ZipFile, source: Path, max_uncompressed_bytes: int
) -> dict[str, bytes]:
    infos = archive.infolist()
    seen: set[str] = set()
    declared_bytes = 0
    for info in infos:
        with _naming_the_file(source):
            # The stdlib cuts ``filename`` at a NUL and, on Windows, turns a backslash into
            # "/"; ``orig_filename`` is the name stored in the archive.
            validate_member_name(info.orig_filename)
            validate_member_name(info.filename)
        if info.filename in seen:
            msg = f"{source} is damaged: duplicate archive entry {info.filename!r}"
            raise CorruptedProjectError(msg)
        seen.add(info.filename)
        if info.flag_bits & 0x1:
            msg = f"{source}: encrypted archive entry {info.filename!r} is not supported"
            raise CorruptedProjectError(msg)
        declared_bytes += info.file_size
    with _naming_the_file(source):
        validate_member_names_distinct_case(info.filename for info in infos)
        validate_member_names_file_or_folder(info.filename for info in infos)
    if declared_bytes > max_uncompressed_bytes:
        msg = (
            f"{source} expands to {declared_bytes} bytes, "
            f"over the limit of {max_uncompressed_bytes} bytes"
        )
        raise ArchiveTooLargeError(
            msg, size_bytes=declared_bytes, limit_bytes=max_uncompressed_bytes
        )
    # A newer mrFOUNDRY may add entries this release does not know, so the schema
    # version is checked before entry names. Unknown entries are only an error
    # for schema versions this release understands.
    _raise_if_schema_is_newer(archive, infos, source, max_uncompressed_bytes)
    for info in infos:
        if not _is_known_entry(info.filename):
            msg = f"{source} is damaged: unexpected archive entry {info.filename!r}"
            raise CorruptedProjectError(msg)

    entries: dict[str, bytes] = {}
    budget = max_uncompressed_bytes
    for info in infos:
        # Directory entries are read too: the declared size cannot be trusted, and data
        # stored under a directory name would otherwise be dropped without an error.
        content, budget = _read_entry(archive, info, source, budget, max_uncompressed_bytes)
        if info.is_dir():
            if content:
                msg = (
                    f"{source} is damaged: directory entry {info.filename!r} "
                    f"holds {len(content)} bytes of data"
                )
                raise CorruptedProjectError(msg)
            continue
        entries[info.filename] = content
    return entries


def _raise_if_schema_is_newer(
    archive: zipfile.ZipFile,
    infos: list[zipfile.ZipInfo],
    source: Path,
    max_uncompressed_bytes: int,
) -> None:
    """Raise :class:`UnsupportedSchemaVersionError` if ``project.json`` is from a newer release.

    Any other problem with ``project.json`` is left for the normal read to report.
    """
    info = next((i for i in infos if i.filename == PROJECT_JSON), None)
    if info is None:
        return
    content, _ = _read_entry(archive, info, source, max_uncompressed_bytes, max_uncompressed_bytes)
    try:
        project_raw = _parse_json_object({PROJECT_JSON: content}, PROJECT_JSON, source)
        _schema_version(project_raw, source)
    except CorruptedProjectError:
        return


def _read_entry(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    source: Path,
    budget: int,
    max_uncompressed_bytes: int,
) -> tuple[bytes, int]:
    """Read one entry without trusting its declared size; return content and budget left."""
    chunks: list[bytes] = []
    try:
        try:
            stream = archive.open(info)
        except ValueError as exc:
            # BytesIO raises ValueError (a file raises OSError) when a damaged header offset
            # makes the stdlib seek to a negative position. Only the open call is covered,
            # so an unrelated ValueError further down is not turned into this error.
            msg = f"{source} is damaged: cannot read archive entry {info.filename!r} ({exc})"
            raise CorruptedProjectError(msg) from exc
        with stream:
            while chunk := stream.read(_READ_CHUNK_BYTES):
                budget -= len(chunk)
                if budget < 0:
                    msg = (
                        f"{source} expands beyond the limit of {max_uncompressed_bytes} bytes "
                        f"(while reading {info.filename!r})"
                    )
                    raise ArchiveTooLargeError(
                        msg,
                        size_bytes=max_uncompressed_bytes - budget,
                        limit_bytes=max_uncompressed_bytes,
                    )
                chunks.append(chunk)
    except (
        zipfile.BadZipFile,
        zlib.error,
        lzma.LZMAError,
        EOFError,
        NotImplementedError,
        OSError,
    ) as exc:
        # OSError: a damaged header offset makes the stdlib seek to a negative position
        # (EINVAL); bz2 and LZMA entries raise OSError and LZMAError on bad data. An error of
        # the file itself comes here too; ``load_project`` reports it as an OSError.
        msg = f"{source} is damaged: cannot read archive entry {info.filename!r} ({exc})"
        raise CorruptedProjectError(msg) from exc
    content = b"".join(chunks)
    if len(content) != info.file_size:
        msg = (
            f"{source} is damaged: archive entry {info.filename!r} has {len(content)} bytes, "
            f"but its header declares {info.file_size}"
        )
        raise CorruptedProjectError(msg)
    return content, budget


def _is_known_entry(name: str) -> bool:
    if name in (PROJECT_JSON, PROVENANCE_JSON):
        return True
    return any(name.startswith(directory) for directory in DATA_DIRS)


def _parse_json_object(entries: Mapping[str, bytes], name: str, source: Path) -> dict[str, Any]:
    content = entries.get(name)
    if content is None:
        msg = f"{source} is not a valid .mrcast project file: {name} is missing"
        raise CorruptedProjectError(msg)
    try:
        data = json.loads(
            content.decode("utf-8"),
            parse_constant=_reject_non_finite_constant,
            parse_float=_parse_finite_float,
        )
    except UnicodeDecodeError as exc:
        msg = f"{source} is damaged: {name} is not valid UTF-8 ({exc})"
        raise CorruptedProjectError(msg) from exc
    except (ValueError, RecursionError) as exc:
        # JSONDecodeError is a ValueError, and so is an integer with too many digits.
        # RecursionError: deeply nested arrays or objects.
        msg = f"{source} is damaged: {name} is not valid JSON ({exc})"
        raise CorruptedProjectError(msg) from exc
    if not isinstance(data, dict):
        msg = f"{source} is damaged: {name} must contain a JSON object"
        raise CorruptedProjectError(msg)
    return data


def _reject_non_finite_constant(literal: str) -> NoReturn:
    # json.loads accepts NaN, Infinity and -Infinity, which RFC 8259 does not allow.
    msg = f"{literal} is not a JSON number"
    raise ValueError(msg)


def _parse_finite_float(literal: str) -> float:
    # A valid JSON number too large for a float (e.g. 1e999) would become infinity.
    value = float(literal)
    if not math.isfinite(value):
        msg = f"number {literal} is out of the floating-point range"
        raise ValueError(msg)
    return value


def _schema_version(project_raw: Mapping[str, Any], source: Path) -> int:
    version = project_raw.get("schema_version")
    if version is None:
        msg = f"{source} is damaged: {PROJECT_JSON} has no schema_version"
        raise CorruptedProjectError(msg)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        msg = (
            f"{source} is damaged: schema_version in {PROJECT_JSON} must be "
            f"a non-negative integer, got {version!r}"
        )
        raise CorruptedProjectError(msg)
    if version > CURRENT_SCHEMA_VERSION:
        msg = (
            f"{source} uses project schema version {version}, but this version of "
            f"mrFOUNDRY supports up to version {CURRENT_SCHEMA_VERSION}; "
            f"update mrFOUNDRY to open it"
        )
        raise NewerSchemaVersionError(msg)
    return version


def _validate[ModelT: (Project, Provenance)](
    model: type[ModelT], data: dict[str, Any], name: str, source: Path
) -> ModelT:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        msg = f"{source} is damaged: {name} does not match the expected schema:\n{exc}"
        raise CorruptedProjectError(msg) from exc
