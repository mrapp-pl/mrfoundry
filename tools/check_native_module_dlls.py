"""Check that Windows finds every DLL that the compiled module of mrf-native links to.

The bundle has no Visual C++ runtime installer, so ``_native.*.pyd`` may import only

- DLLs that are part of Windows (:data:`WINDOWS_DLLS` and the ``api-ms-win-*`` API sets, which
  include the Universal C Runtime);
- DLLs of the bundle in a folder where Windows looks for them (:func:`search_folders`).

A copy inside the folder of another package does not count: it is found only when that package
happens to be loaded first. The check also follows the imports of the bundled DLLs it finds,
except those of the Python DLL, which is loaded before any extension module. It compares names
only: it does not see a bundled DLL that is too old or built for another processor.

The import tables are read with ``pefile``, which PyInstaller installs on Windows only, so this
needs the build environment (``installer`` group) on Windows.

Usage (from the repository root, in the build environment)::

    uv run --no-sync python tools/check_native_module_dlls.py dist/mrfoundry
"""

from __future__ import annotations

import argparse
import importlib
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

MODULE_DIR = "_internal/mrfoundry/native"
MODULE_PATTERN = "_native.*.pyd"

# DLLs of Windows itself that the module may import. Add a name only when it is in System32 of
# a clean Windows 10; the Visual C++ runtime (msvcp140, vcruntime140, vcomp140, ...) is not.
WINDOWS_DLLS = frozenset({"kernel32.dll"})
WINDOWS_API_SET_PREFIX = "api-ms-win-"

PYTHON_DLL = re.compile(r"python3\d*\.dll\Z")
# Wheels repaired with delvewheel carry copies with a hash in the name (msvcp140-<hash>.dll).
VC_RUNTIME_DLL = re.compile(r"(?:msvcp|vcruntime|vcomp|concrt|vccorlib)\d+[\w-]*\.dll\Z")


def is_windows_dll(name: str) -> bool:
    name = name.lower()
    return name in WINDOWS_DLLS or name.startswith(WINDOWS_API_SET_PREFIX)


def search_folders(bundle: Path) -> tuple[Path, ...]:
    """The folders of the bundle where Windows looks for a DLL that the module links to.

    CPython loads an extension module with LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR (the folder of the
    module) and LOAD_LIBRARY_SEARCH_DEFAULT_DIRS (Python/dynload_win.c). The second one covers
    the folder of the executable, System32, and the folder given to SetDllDirectoryW, which the
    PyInstaller bootloader sets to ``_internal`` (bootloader/src/pyi_main.c).
    """
    return (bundle / MODULE_DIR, bundle, bundle / "_internal")


def read_imports(path: Path) -> list[str]:
    """The DLL names in the import and delay-import tables of a PE file."""
    pefile: Any = importlib.import_module("pefile")
    with pefile.PE(str(path), fast_load=True) as pe:
        pe.parse_data_directories(
            directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ]
        )
        entries = [
            *getattr(pe, "DIRECTORY_ENTRY_IMPORT", []),
            *getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", []),
        ]
        return [entry.dll.decode("ascii") for entry in entries]


def find_dll(name: str, folders: tuple[Path, ...]) -> Path | None:
    """The first file called ``name`` (any letter case) directly in one of ``folders``."""
    for folder in folders:
        for path in sorted(folder.iterdir()):
            if path.name.lower() == name.lower() and path.is_file():
                return path
    return None


def check_bundle(bundle: Path, imports_of: Callable[[Path], list[str]] = read_imports) -> list[str]:
    """Check ``bundle`` (``dist/mrfoundry``); print what was found, return the problems."""
    modules = sorted((bundle / MODULE_DIR).glob(MODULE_PATTERN))
    if len(modules) != 1:
        return [f"expected one {MODULE_DIR}/{MODULE_PATTERN}, found {len(modules)}"]
    copies = [
        path.relative_to(bundle).as_posix()
        for path in sorted(bundle.rglob("*"))
        if VC_RUNTIME_DLL.match(path.name.lower())
    ]
    print(f"Visual C++ runtime DLLs in the bundle: {len(copies)}")
    for copy in copies:
        print(f"  {copy}")

    folders = search_folders(bundle)
    problems: list[str] = []
    seen: set[str] = set()
    pending = [modules[0]]
    while pending:
        file = pending.pop()
        imports = imports_of(file)
        print(f"{file.name} imports: {' '.join(imports)}")
        if not imports:
            problems.append(f"{file.name}: no imports found, so the check read nothing")
        for name in imports:
            if name.lower() in seen or is_windows_dll(name):
                continue
            seen.add(name.lower())
            found = find_dll(name, folders)
            if found is None:
                problems.append(
                    f"{file.name} imports {name}, which is neither a known Windows DLL "
                    "(WINDOWS_DLLS in tools/check_native_module_dlls.py) nor in a folder of the "
                    "bundle where Windows looks for it"
                )
                continue
            print(f"  {name}: {found.relative_to(bundle).as_posix()}")
            if not PYTHON_DLL.match(name.lower()):
                pending.append(found)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("bundle", type=Path, help="onedir bundle directory (dist/mrfoundry)")
    args = parser.parse_args(argv)
    problems = check_bundle(args.bundle)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("OK: Windows finds every DLL that the compiled module of mrf-native links to")
    return 0


if __name__ == "__main__":
    sys.exit(main())
