"""Check that the PySide6 and shiboken6 Python modules are loose files in the app bundle.

Both are LGPL-licensed, and ``installer/README.md`` says they are separate files. PyInstaller
packs pure-Python modules into the PYZ archive inside each executable unless
``module_collection_mode`` in ``installer/mrfoundry.spec`` says otherwise. This check fails when

- a module of :data:`PACKAGES` is in a PYZ archive of ``mrfoundry.exe`` or ``mrf.exe``;
- a file of :data:`REQUIRED_FILES` is not under ``_internal``;
- an executable is missing, cannot be read, or has no PYZ archive with the app in it.

The executables are read as in ``tools/check_bundle_packages.py``, so this needs the build
environment (``installer`` group).

Usage (from the repository root, in the build environment)::

    uv run --no-sync python tools/check_bundle_loose_modules.py dist/mrfoundry
"""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Loaded by name (tools/ is not a package); typed Any on purpose.
packages_tool: Any = importlib.import_module("check_bundle_packages")

# Top-level packages whose Python modules must not be in a PYZ archive.
PACKAGES: tuple[str, ...] = ("PySide6", "shiboken6")

# Files under _internal, one for each module found in the PYZ archives before the fix (#245).
REQUIRED_FILES: tuple[str, ...] = (
    "PySide6/__init__.py",
    "PySide6/support/__init__.py",
    "PySide6/support/deprecated.py",
    "shiboken6/__init__.py",
)


def check_bundle(bundle: Path) -> list[str]:
    """Check ``bundle`` (``dist/mrfoundry``); print what was checked, return the problems."""
    problems = [
        f"_internal/{name} is not a file in the bundle"
        for name in REQUIRED_FILES
        if not (bundle / "_internal" / name).is_file()
    ]
    executables, missing = packages_tool.find_executables(bundle)
    problems.extend(missing)
    for exe in executables:
        try:
            archives = packages_tool.pyz_modules(exe)
        except packages_tool.UnreadableExecutableError as error:
            problems.append(str(error))
            continue
        if not archives:
            problems.append(f"{exe.name}: no PYZ archive found")
        for archive, modules in archives.items():
            where = f"{exe.name} {archive}"
            packed = sorted(m for m in modules if packages_tool.top_level(m) in PACKAGES)
            print(f"{where}: {len(modules)} modules checked, PySide6/shiboken6: {len(packed)}")
            if not any(
                packages_tool.top_level(m) == packages_tool.EXPECTED_TOP_LEVEL for m in modules
            ):
                problems.append(f"{where}: no {packages_tool.EXPECTED_TOP_LEVEL} module in the PYZ")
            if packed:
                problems.append(f"{where}: modules that must be loose files: {', '.join(packed)}")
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
    print(f"OK: the {', '.join(PACKAGES)} modules are loose files in {args.bundle}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
