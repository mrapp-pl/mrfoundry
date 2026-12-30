"""Check that every distribution in the Windows (or Linux) bundle has a THIRD-PARTY-NOTICES entry.

Refs #245 (coverage gaps, point 1). The build step that greps the notices file checks seven
names only; ``tools/third_party_licenses.py --check`` checks the runtime closure of ``mrf-app``
against the file, not what the bundle really holds. This tool starts from the bundle.

The bundle has no ``*.dist-info`` for every distribution (run 47970751142 had 3 of 11 workspace
packages), so the folder list alone is not enough. Two places hold the code, as in
``tools/check_bundle_packages.py`` (whose archive reader is reused here):

- ``_internal``: top-level folders and top-level ``*.pyd`` files (a ``*.dist-info`` folder
  counts as its distribution name);
- the PYZ archive in ``mrfoundry.exe`` and ``mrf.exe`` (top-level module names); in a Linux
  bundle the executables are ``mrfoundry`` and ``mrf``, found the same way as in
  ``check_bundle_packages.py`` (``find_executables``).

In a Linux bundle only the PYZ half is complete: ``_internal`` is read for folders and Windows
``*.pyd`` files, not for Linux extension modules (``*.so``) at its top level.

Each top-level name is mapped to its distribution(s) with
``importlib.metadata.packages_distributions()`` of the build environment, and every distribution
must have a line ``<name> <version>`` in ``licenses/THIRD-PARTY-NOTICES.txt`` of the bundle (the
format of the notices index and of the build step, names compared as PEP 503 names).

Exceptions, all printed (never silent):

- the own packages: distributions ``mrfoundry`` and ``mrf-*`` (their license is the project's);
- ``NOT_IN_BUNDLE`` of ``tools/third_party_licenses.py`` (pyside6-addons, -pdf, -webengine): they
  share the ``PySide6`` folder with PySide6-Essentials, so the folder name maps to them too, but
  none of their files is in the bundle (evidence in the comment of ``NOT_IN_BUNDLE``);
- standard-library modules (``sys.stdlib_module_names``);
- names with no installed distribution (PyInstaller's own modules such as ``pyimod01_archive``,
  extension modules of the interpreter, ``base_library.zip``, ...). They are listed as
  "no distribution" and do not fail the check: they cannot have a notice line by distribution.

One line per distribution does not cover the libraries inside its wheel. For h5py they are
checked as well: every library in ``_internal/h5py`` and ``_internal/h5py.libs`` must have an
entry in ``tools/notices_h5py.py``, and that entry must be in the notices file.

Usage (from the repository root, in the build environment)::

    uv run --no-sync python tools/check_bundle_notices.py dist/mrfoundry

Exit code 1 when a distribution or a library of the h5py wheel has no notice line, when the
notices file is missing, or when the same sanity checks as in
``check_bundle_packages.py`` fail (no ``_internal``, missing or unreadable executable,
no PYZ, no ``mrfoundry`` module in a PYZ). The modules of an unreadable executable
are not known, so the coverage line then says that it is incomplete.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Loaded by name (tools/ is not a package); typed Any on purpose.
packages_tool: Any = importlib.import_module("check_bundle_packages")
licenses_tool: Any = importlib.import_module("third_party_licenses")
notices_h5py: Any = importlib.import_module("notices_h5py")

NOTICES_RELATIVE = Path("licenses") / "THIRD-PARTY-NOTICES.txt"

# Own distributions: no third-party notice. "mrfoundry" is the mrf-app package's import name too.
OWN_PREFIX = "mrf-"
OWN_NAMES = frozenset({"mrfoundry"})

_DIST_INFO = re.compile(r"^(.+?)-[^-]+\.dist-info$", re.IGNORECASE)
_NOTICE_LINE = re.compile(r"^(\S+) (\S+)$", re.MULTILINE)
_SEPARATORS = re.compile(r"[-_.]+")

# Distribution name and version, as importlib.metadata reports them.
Dist = tuple[str, str]


def canonical(name: str) -> str:
    """PEP 503 name: lowercase, runs of ``-``, ``_``, ``.`` read as ``-``."""
    return _SEPARATORS.sub("-", name).lower()


def is_own(dist_name: str) -> bool:
    key = canonical(dist_name)
    return key in OWN_NAMES or key.startswith(OWN_PREFIX)


def internal_top_levels(names: Iterable[str]) -> tuple[set[str], set[str]]:
    """Return ``(import names, distribution names)`` from the ``_internal`` entry names.

    A folder is an import name, a ``*.pyd`` file contributes its name up to the first dot, a
    ``*.dist-info`` folder is a distribution name. Other files (DLLs, data) are ignored.
    """
    imports: set[str] = set()
    dists: set[str] = set()
    for name in names:
        match = _DIST_INFO.match(name)
        if match:
            dists.add(match.group(1))
        elif name.lower().endswith(".pyd"):
            imports.add(name.split(".", 1)[0])
        elif "." not in name and name != "__pycache__":
            imports.add(name)
    return imports, dists


def installed_distributions() -> dict[str, list[Dist]]:
    """Map each top-level import name to its installed ``(name, version)`` distributions."""
    result: dict[str, list[Dist]] = {}
    for top, names in importlib.metadata.packages_distributions().items():
        result[top] = [(n, importlib.metadata.version(n)) for n in names]
    return result


def notice_entries(text: str) -> set[tuple[str, str]]:
    """Return the ``(canonical name, version)`` pairs that have a ``<name> <version>`` line."""
    return {(canonical(m.group(1)), m.group(2)) for m in _NOTICE_LINE.finditer(text)}


class Coverage:
    """Result of :func:`check_coverage`."""

    def __init__(self) -> None:
        self.covered: list[Dist] = []
        self.missing: list[Dist] = []
        self.own: list[str] = []
        self.not_in_bundle: list[str] = []
        self.stdlib: list[str] = []
        self.no_distribution: list[str] = []

    def summary(self) -> str:
        return (
            f"{len(self.covered) + len(self.missing)} third-party distributions "
            f"({len(self.covered)} with a notice, {len(self.missing)} without); "
            f"own: {', '.join(self.own) or 'none'}; "
            f"not in bundle (shared folder): {', '.join(self.not_in_bundle) or 'none'}; "
            f"standard library: {len(self.stdlib)} modules; "
            f"no distribution: {', '.join(self.no_distribution) or 'none'}"
        )


def check_coverage(
    imports: Iterable[str],
    dist_names: Iterable[str],
    installed: Mapping[str, list[Dist]],
    notices_text: str,
) -> Coverage:
    """Check that every distribution behind ``imports`` and ``dist_names`` has a notice line.

    ``imports`` are top-level import names (folders in ``_internal``, modules of the PYZ),
    ``dist_names`` are distribution names read from ``*.dist-info`` folders, ``installed`` is
    the result of :func:`installed_distributions`, ``notices_text`` the notices file.
    """
    result = Coverage()
    stdlib: frozenset[str] = sys.stdlib_module_names
    versions = {canonical(n): v for dists in installed.values() for n, v in dists}
    wanted: dict[str, Dist] = {}
    own: set[str] = set()
    not_in_bundle: set[str] = set()
    for top in sorted(set(imports)):
        if top in OWN_NAMES:
            own.add(top)
            continue
        if top in stdlib:
            result.stdlib.append(top)
            continue
        dists = installed.get(top)
        if not dists:
            result.no_distribution.append(top)
            continue
        for name, version in dists:
            if is_own(name):
                own.add(canonical(name))
            elif canonical(name) in licenses_tool.NOT_IN_BUNDLE:
                not_in_bundle.add(canonical(name))
            else:
                wanted[canonical(name)] = (name, version)
    for name in sorted(set(dist_names)):
        key = canonical(name)
        if is_own(key):
            own.add(key)
        elif key in versions:
            wanted[key] = (name, versions[key])
        else:
            result.no_distribution.append(f"{name} (dist-info)")
    entries = notice_entries(notices_text)
    for key, (name, version) in sorted(wanted.items()):
        target = result.covered if (key, version) in entries else result.missing
        target.append((name, version))
    result.own = sorted(own)
    result.not_in_bundle = sorted(not_in_bundle)
    return result


def h5py_problems(internal: Path, notices_text: str) -> list[str]:
    """Problems with the libraries of the h5py wheel in ``internal``; none without h5py."""
    paths = sorted(
        file.relative_to(internal).as_posix()
        for folder in notices_h5py.FOLDERS
        for file in (internal / folder).rglob("*")
        if file.is_file()
    )
    problems = [
        f"{path} is a library of the h5py wheel without an entry in tools/notices_h5py.py"
        for path in notices_h5py.unmapped_libraries(paths)
    ]
    lines = set(notices_text.splitlines())
    libraries = notices_h5py.libraries_in(paths)
    problems += [
        f"{lib.name} {lib.version} is in the bundle but has no line in {NOTICES_RELATIVE}"
        for lib in libraries
        if f"{lib.name} {lib.version}" not in lines
    ]
    if paths:
        print(f"libraries of the h5py wheel: {', '.join(lib.name for lib in libraries) or 'none'}")
    return problems


def check_bundle(bundle: Path) -> list[str]:
    """Check ``bundle`` (``dist/mrfoundry``); print what was checked, return the problems."""
    internal = bundle / "_internal"
    if not internal.is_dir():
        return [f"{internal} does not exist"]
    notices = bundle / NOTICES_RELATIVE
    if not notices.is_file():
        return [f"{notices} does not exist"]
    problems: list[str] = []
    imports, dist_names = internal_top_levels(p.name for p in internal.iterdir())
    executables, missing = packages_tool.find_executables(bundle)
    problems.extend(missing)
    unreadable: list[str] = []
    for exe in executables:
        exe_name = exe.name
        try:
            archives = packages_tool.pyz_modules(exe)
        except packages_tool.UnreadableExecutableError as error:
            problems.append(str(error))
            unreadable.append(exe_name)
            continue
        if not archives:
            problems.append(f"{exe_name}: no PYZ archive found")
        for archive, modules in archives.items():
            tops = {packages_tool.top_level(m) for m in modules}
            if packages_tool.EXPECTED_TOP_LEVEL not in tops:
                problems.append(f"{exe_name} {archive}: no mrfoundry module in the PYZ")
            imports |= tops
    notices_text = notices.read_text(encoding="utf-8")
    result = check_coverage(imports, dist_names, installed_distributions(), notices_text)
    note = f" (incomplete, modules not known: {', '.join(unreadable)})" if unreadable else ""
    print(f"notices coverage{note}: {result.summary()}")
    for name, version in result.missing:
        problems.append(f"{name} {version} is in the bundle but has no line in {NOTICES_RELATIVE}")
    problems.extend(h5py_problems(internal, notices_text))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bundle", type=Path, help="onedir bundle folder (dist/mrfoundry)")
    args = parser.parse_args(argv)
    problems = check_bundle(args.bundle)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1
    print(f"OK: every distribution in {args.bundle} has a notice")
    return 0


if __name__ == "__main__":
    sys.exit(main())
