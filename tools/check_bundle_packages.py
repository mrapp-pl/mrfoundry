"""Check that no dev or build-only package or GPU vendor runtime is in the app bundle.

The build environment has no ``dev`` group (``uv sync --no-dev`` in build-windows.yml) and the
spec excludes setuptools, but a package can still reach the bundle by an optional import.
Run 47730625657 had jsonschema, jsonschema_specifications, rpds and setuptools folders in
``_internal``; run 47739817206 also had 131 setuptools and 2 _distutils_hack entries in the PYZ
archives of ``mrfoundry.exe`` and ``mrf.exe`` (see the ``excludes`` comment in
``installer/mrfoundry.spec``).

Three places are checked:

- ``_internal``: top-level folders and ``*.dist-info`` folders, by name;
- every file under the bundle folder, for a GPU vendor runtime library
  (:data:`FORBIDDEN_NATIVE_LIBRARIES`, matched case-insensitively on the file name): the
  installer must not ship one (``OpenCL.dll`` comes with the GPU driver on the user's computer,
  and the CUDA, HIP and oneAPI/SYCL runtimes are never bundled);
- the PYZ archive embedded in each executable (pure-Python modules go there, not to
  ``_internal``). The executables are read with ``PyInstaller.archive.readers``, the reader of
  PyInstaller's own archive viewer (``pyi-archive_viewer``), so this tool needs the build
  environment (``installer`` group).

A module counts when its top-level name is in :data:`FORBIDDEN` (``setuptools`` and
``setuptools._distutils`` both count for ``setuptools``). Names are compared case-insensitively,
with ``-`` read as ``_`` (distribution names in ``*.dist-info``).

The executables are ``mrfoundry.exe`` and ``mrf.exe`` in a Windows bundle and ``mrfoundry`` and
``mrf`` in a Linux one (``installer/README.md``: the same spec also builds on Linux); for each
of the two, the Windows name is taken if that file exists, else the Linux name.

Usage (from the repository root, in the build environment)::

    uv run --no-sync python tools/check_bundle_packages.py dist/mrfoundry

Exit code 1 when a forbidden package or GPU vendor runtime library is found, when an executable
cannot be read, has no PYZ archive or an empty one, or when ``mrfoundry`` is not in a PYZ (a sign
that the check read the wrong thing).
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

# Top-level import names (and distribution names) that must not be in the bundle.
FORBIDDEN: tuple[str, ...] = (
    "jsonschema",
    "jsonschema_specifications",
    "referencing",
    "rpds",
    "rpds_py",  # distribution name of rpds (its *.dist-info folder)
    "setuptools",
    "pkg_resources",
    "_distutils_hack",
    "distutils",
    "pytest",
    "_pytest",
    "hypothesis",
    "mypy",
    "ruff",
    "importlinter",
    "grimp",
    "PyInstaller",
)

# File name patterns (fnmatch, compared case-insensitively) of GPU vendor runtime libraries that
# must not be anywhere in the bundle: the installer never ships a GPU vendor runtime. OpenCL.dll
# comes with the GPU driver on the user's computer, and the CUDA, HIP and oneAPI/SYCL runtimes
# are never bundled. Windows names first, then the Linux names of the same libraries
# (the same spec also builds on Linux, installer/README.md).
FORBIDDEN_NATIVE_LIBRARIES: tuple[str, ...] = (
    "OpenCL.dll",  # OpenCL ICD loader: installed with the GPU driver
    "cudart*.dll",  # NVIDIA CUDA runtime (cudart64_12.dll): never bundled
    "nvcuda.dll",  # NVIDIA CUDA driver API: part of the NVIDIA driver
    "amdhip*.dll",  # AMD HIP runtime (amdhip64_6.dll): never bundled
    "sycl*.dll",  # Intel oneAPI/SYCL runtime (sycl8.dll): never bundled
    "libOpenCL.so*",  # OpenCL ICD loader on Linux
    "libcudart.so*",  # NVIDIA CUDA runtime on Linux
    "libamdhip64.so*",  # AMD HIP runtime on Linux
    "libsycl.so*",  # Intel oneAPI/SYCL runtime on Linux
)

# The executables of the bundle (installer/mrfoundry.spec: EXE name="mrfoundry" and "mrf"), with
# their Windows names. A Linux bundle has the same names without ".exe" (see find_executables).
EXECUTABLES: tuple[str, ...] = ("mrfoundry.exe", "mrf.exe")
WINDOWS_SUFFIX = ".exe"

# A module every PYZ of the app must have: if it is missing, the archive read is not the app's.
EXPECTED_TOP_LEVEL = "mrfoundry"

# Type code of a PYZ entry in PyInstaller's CArchive (PKG) table of contents
# (PKG_ITEM_PYZ in PyInstaller/archive/readers.py).
PKG_ITEM_PYZ = "z"

_DIST_INFO = re.compile(r"^(.+?)-[^-]+\.dist-info$", re.IGNORECASE)


def _normalize(name: str) -> str:
    return name.replace("-", "_").lower()


_FORBIDDEN_NORMALIZED = frozenset(_normalize(name) for name in FORBIDDEN)


def top_level(module: str) -> str:
    """Return the top-level package of a dotted module name."""
    return module.split(".", 1)[0]


def forbidden_modules(modules: Iterable[str]) -> list[str]:
    """Return the module names whose top-level package is forbidden, sorted."""
    return sorted(m for m in modules if _normalize(top_level(m)) in _FORBIDDEN_NORMALIZED)


def forbidden_internal_entries(names: Iterable[str]) -> list[str]:
    """Return the ``_internal`` entry names that are a forbidden package or its dist-info."""
    found = []
    for name in names:
        match = _DIST_INFO.match(name)
        key = match.group(1) if match else name
        if _normalize(key) in _FORBIDDEN_NORMALIZED:
            found.append(name)
    return sorted(found)


def forbidden_native_libraries(bundle: Path) -> list[tuple[str, str]]:
    """Return ``(path, pattern)`` for every GPU vendor runtime library under ``bundle``.

    ``path`` is relative to ``bundle``, with ``/`` as separator; ``pattern`` is the entry of
    :data:`FORBIDDEN_NATIVE_LIBRARIES` it matches. Any entry that is not a directory counts (a
    symbolic link too); symbolic links to folders are not followed. Sorted by path.

    A folder that cannot be read raises :class:`OSError` instead of being skipped, so the check
    never passes on a bundle it could not read in full.
    """
    found: list[tuple[str, str]] = []
    for folder, _dirs, files in os.walk(bundle, onerror=_raise):
        for file_name in files:
            name = file_name.lower()
            pattern = next(
                (p for p in FORBIDDEN_NATIVE_LIBRARIES if fnmatch.fnmatchcase(name, p.lower())),
                None,
            )
            if pattern is not None:
                path = Path(folder, file_name)
                found.append((path.relative_to(bundle).as_posix(), pattern))
    return sorted(found)


def _raise(error: OSError) -> None:
    raise error


def group_by_top_level(modules: Iterable[str]) -> str:
    """Summarize module names by top-level package, e.g. ``setuptools: 131 modules``."""
    counts: dict[str, int] = {}
    for module in modules:
        name = top_level(module)
        counts[name] = counts.get(name, 0) + 1
    return ", ".join(
        f"{name}: {n} module{'' if n == 1 else 's'}" for name, n in sorted(counts.items())
    )


class UnreadableExecutableError(Exception):
    """PyInstaller's reader cannot read an executable; the message names the file."""


def pyz_modules(executable: Path) -> dict[str, list[str]]:
    """Return the module names of every PYZ archive embedded in ``executable``.

    Keys are the names of the PYZ entries in the executable's CArchive (``PYZ.pyz`` with
    PyInstaller 6), values the module names in that archive.

    Raises :class:`UnreadableExecutableError` when the reader fails on the file (truncated, empty
    or not built by PyInstaller), so a caller can report it with the other problems.
    """
    # Imported here: PyInstaller is in the build environment only (installer group).
    from PyInstaller.archive.readers import CArchiveReader

    archives: dict[str, list[str]] = {}
    try:
        package = CArchiveReader(str(executable))
        for name, entry in package.toc.items():
            if entry[-1] == PKG_ITEM_PYZ:
                modules = list(package.open_embedded_archive(name).toc.keys())
                if not all(isinstance(module, str) for module in modules):
                    raise TypeError(f"a module name in {name} is not a string")
                archives[name] = modules
    except Exception as error:
        # Every type on purpose: the reader raises its own ArchiveReadError only when a magic
        # pattern is missing. Other damage surfaces as struct.error, EOFError, OSError, ...
        raise UnreadableExecutableError(
            f"{executable.name}: PyInstaller's reader cannot read the executable "
            f"({type(error).__name__}: {error})"
        ) from error
    return archives


def find_executables(bundle: Path) -> tuple[list[Path], list[str]]:
    """Return the executables found in ``bundle`` and a problem for each one that is missing.

    For each name of :data:`EXECUTABLES` the Windows file (``mrf.exe``) is taken if it exists,
    else the Linux file without the suffix (``mrf``). Only regular files count.
    """
    found: list[Path] = []
    problems: list[str] = []
    for windows_name in EXECUTABLES:
        windows = bundle / windows_name
        linux = bundle / windows_name.removesuffix(WINDOWS_SUFFIX)
        exe = next((path for path in (windows, linux) if path.is_file()), None)
        if exe is None:
            problems.append(f"{windows} does not exist, nor does {linux}")
        else:
            found.append(exe)
    return found, problems


def check_bundle(bundle: Path) -> list[str]:
    """Check ``bundle`` (``dist/mrfoundry``); print what was checked, return the problems."""
    problems: list[str] = []
    internal = bundle / "_internal"
    if not internal.is_dir():
        return [f"{internal} does not exist"]
    entries = [p.name for p in internal.iterdir()]
    found = forbidden_internal_entries(entries)
    print(f"_internal: {len(entries)} entries checked, forbidden: {', '.join(found) or 'none'}")
    if found:
        problems.append(f"dev or build-only packages in _internal: {', '.join(found)}")

    libraries = forbidden_native_libraries(bundle)
    print(f"GPU vendor runtime libraries in the bundle: {len(libraries)}")
    for path, pattern in libraries:
        problems.append(f"GPU vendor runtime library in the bundle: {path} (matches {pattern})")

    executables, missing = find_executables(bundle)
    problems.extend(missing)
    for exe in executables:
        exe_name = exe.name
        try:
            archives = pyz_modules(exe)
        except UnreadableExecutableError as error:
            problems.append(str(error))
            continue
        if not archives:
            problems.append(f"{exe_name}: no PYZ archive found")
            continue
        for archive, modules in archives.items():
            found = forbidden_modules(modules)
            print(f"{exe_name} {archive}: {len(modules)} modules checked, forbidden: {len(found)}")
            if not modules:
                problems.append(f"{exe_name} {archive}: the PYZ archive is empty")
            elif not any(top_level(m) == EXPECTED_TOP_LEVEL for m in modules):
                problems.append(f"{exe_name} {archive}: no {EXPECTED_TOP_LEVEL} module in the PYZ")
            if found:
                where = f"{exe_name} {archive}"
                summary = group_by_top_level(found)
                problems.append(f"{where}: dev or build-only modules in the PYZ ({summary})")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bundle", type=Path, help="onedir bundle folder (dist/mrfoundry)")
    args = parser.parse_args(argv)
    problems = check_bundle(args.bundle)
    if problems:
        # Each problem is printed once, on stderr (the lines above only give counts).
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1
    print(f"OK: none of {', '.join(FORBIDDEN_NATIVE_LIBRARIES)} is in {args.bundle}")
    print(f"OK: none of {', '.join(FORBIDDEN)} is in {args.bundle}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
