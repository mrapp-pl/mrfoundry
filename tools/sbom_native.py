"""CycloneDX supplement for the native components of the onedir bundle (SBOM gap, see below).

The release SBOMs of ``release.yml`` come from Syft reading ``uv.lock``. They list Python
distributions. They do not list what the wheels bundle as native libraries: the DLLs in
``vtk.libs`` and ``cadquery_ocp_novtk.libs``, the libraries in the h5py wheel, the CPython
runtime DLL or the Microsoft Visual C++ runtime DLLs. This tool writes a second
CycloneDX JSON file for those, from facts the repository already holds:

* the native binaries inventory (``native-binaries.json`` of ``tools/native_binaries_inventory.py``,
  the ``native-binaries-inventory`` artifact of the Windows build): path, size and SHA-256 of
  every native file in the bundle;
* the notices modules (``tools/notices_vtk.py``, ``tools/notices_ocp.py``,
  ``tools/notices_qt.py``, ``tools/notices_native.py``, ``tools/notices_h5py.py``): library
  name, version and the license text the upstream file states, with the source of each version.

Rules:

* A ``version`` is written only where a notices module gives one. A library whose notices
  version is ``TODO(source)``, and any library whose wheel in the inventory is not the version
  the notices were checked for, gets no ``version`` field. CPython and the MSVC runtime get none
  either: the inventory holds no version resource. The one other source is the inventory's owner
  label, for our own extension module (``mrf-native <version>``).
* A license is written only as ``license.name``, the text "as stated" by the notices module (which
  repeats what the upstream license file states), or by the ``pyproject.toml`` of ``mrf-native``
  for our own module. No SPDX id is derived and no conclusion drawn.
* The SHA-256 of each DLL comes from the inventory; the tool never reads the bundle itself.

Usage (standard library only)::

    python3 tools/sbom_native.py native-binaries.json mrfoundry-sbom-native.cdx.json

Prints a summary and, on stderr, the notices DLLs the inventory does not contain. Exit code 1
when a file that a component is compiled into is missing, or when a library of the h5py wheel
has no entry in ``tools/notices_h5py.py``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Loaded by name (tools/ is not a package); typed Any on purpose.
notices_h5py: Any = importlib.import_module("notices_h5py")
notices_native: Any = importlib.import_module("notices_native")
notices_ocp: Any = importlib.import_module("notices_ocp")
notices_qt: Any = importlib.import_module("notices_qt")
notices_vtk: Any = importlib.import_module("notices_vtk")

SPEC_VERSION = "1.6"
PROP = "mrfoundry:"
MSVC_RE = re.compile(
    r"^(msvcp|vcruntime|vcomp|concrt|vccorlib)\d+(_\d+)?(-[0-9a-f]{32})?\.dll$", re.I
)
CPYTHON_RE = re.compile(r"^python3\d*\.dll$", re.I)
# delvewheel renames the DLLs it vendors to "<stem>-<32 hex>.dll" (content hash).
DELVEWHEEL_HASH = r"-[0-9a-f]{32}"
# Our own extension module: its distribution and the license its pyproject.toml declares (a test
# compares the two; this tool runs without the package installed).
OWN_NATIVE = "mrf-native"
OWN_LICENSE = "PolyForm-Noncommercial-1.0.0"
UNOWNED = ("(none)", "(ambiguous)")
Entry = dict[str, Any]  # one file of the inventory: path, size, sha256, owner


class InventoryError(ValueError):
    """``native-binaries.json`` cannot be read or does not have the expected shape."""


def _check_inventory(data: object) -> list[dict[str, Any]]:
    """The groups of a parsed inventory; raises ``InventoryError`` naming the first bad part."""
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise InventoryError('not a JSON object with a "groups" list')
    groups: list[dict[str, Any]] = data["groups"]
    for i, group in enumerate(groups):
        if not isinstance(group, dict) or not isinstance(group.get("owner"), str):
            raise InventoryError(f'groups[{i}] is not an object with an "owner" string')
        if not isinstance(group.get("files"), list):
            raise InventoryError(f'groups[{i}] has no "files" list')
        for j, f in enumerate(group["files"]):
            ok = (
                isinstance(f, dict)
                and isinstance(f.get("path"), str)
                and isinstance(f.get("sha256"), str)
                and isinstance(f.get("size"), int)
                and not isinstance(f.get("size"), bool)
            )
            if not ok:
                raise InventoryError(
                    f'groups[{i}].files[{j}] is not an object with "path", "size" and "sha256"'
                )
    return groups


def load_inventory(path: Path) -> list[Entry]:
    """Flatten ``native-binaries.json`` to one dict per file, with the owner label added.

    Raises ``InventoryError`` (with the reason, not the path) for a file that cannot be read,
    is not UTF-8 JSON, or does not have the shape ``tools/native_binaries_inventory.py`` writes.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InventoryError(error.strerror or str(error)) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InventoryError(f"not UTF-8 JSON: {error}") from error
    groups = _check_inventory(data)
    return [{**f, "owner": group["owner"]} for group in groups for f in group["files"]]


def _owner_version(files: Iterable[Entry], dist: str) -> str | None:
    """The version of ``dist`` as the inventory names it ("<name> <version>")."""
    for f in files:
        name, _, version = str(f["owner"]).rpartition(" ")
        if name.lower().replace("_", "-") == dist and version:
            return version
    return None


def _file_component(entry: Entry) -> dict[str, Any]:
    return {
        "type": "file",
        "bom-ref": f"file:{entry['path']}",
        "name": entry["path"],
        "hashes": [{"alg": "SHA-256", "content": entry["sha256"]}],
        "properties": [
            {"name": f"{PROP}size-bytes", "value": str(entry["size"])},
            {"name": f"{PROP}inventory-owner", "value": entry["owner"]},
        ],
    }


def _by_dll(files: list[Entry], dll: str, suffix: str) -> list[Entry]:
    """Files named ``<dll><suffix>``, where suffix is a regex (the delvewheel hash or version)."""
    pattern = re.compile(rf"^{re.escape(dll)}{suffix}\.dll$", re.I)
    return [f for f in files if pattern.match(f["path"].rsplit("/", 1)[-1])]


def _find_carrier(files: list[Entry], rel: str) -> list[Entry]:
    """Inventory files at ``_internal/<rel>``; ``<hash>`` in ``rel`` is the delvewheel hash."""
    head, sep, tail = rel.partition("<hash>")
    pattern = (
        f"{re.escape('_internal/' + head)}{DELVEWHEEL_HASH[1:] if sep else ''}{re.escape(tail)}"
    )
    regex = re.compile(f"^{pattern}$", re.I)
    return [f for f in files if regex.match(str(f["path"]))]


def _library(
    ref: str,
    name: str,
    version: str | None,
    license_name: str | None,
    files: list[Entry],
    properties: list[tuple[str, str]],
    description: str | None = None,
) -> dict[str, Any]:
    comp: dict[str, Any] = {"type": "library", "bom-ref": ref, "name": name}
    if version:
        comp["version"] = version
    if description:
        comp["description"] = description
    if license_name:
        comp["licenses"] = [{"license": {"name": license_name}}]
    comp["properties"] = [{"name": PROP + k, "value": v} for k, v in properties]
    if files:
        comp["components"] = [_file_component(f) for f in files]
    return comp


def _usable_version(version: str) -> str | None:
    """A notices version, or ``None`` where it says TODO or unknown."""
    return None if "TODO" in version or version.lower().startswith("unknown") else version


# Ends the ``missing`` entry of a component without a DLL of its own whose carrier file is absent.
CARRIER_SUFFIX = " (compiled into)"


def vtk_components(files: list[Entry], missing: list[str]) -> list[dict[str, Any]]:
    """Libraries vendored by VTK, from ``notices_vtk.LIBRARIES``."""
    wheel = _owner_version(files, "vtk")
    checked = wheel == notices_vtk.VTK_VERSION
    result = []
    for lib in notices_vtk.LIBRARIES:
        found: list[Entry] = []
        for dll in lib.dlls:
            # VTK's own DLLs are "<stem>-<vtk version>.dll"; those delvewheel copied in
            # (openxr_loader) are "<stem>-<hash>.dll" (see VendoredLibrary.dlls).
            hits = [
                f
                for f in _by_dll(
                    files, dll, rf"(?:-{re.escape(notices_vtk.VTK_VERSION)}|{DELVEWHEEL_HASH})"
                )
                if "vtk.libs/" in f["path"]
            ]
            if not hits:
                missing.append(f"{lib.name}: {dll}-<{notices_vtk.VTK_VERSION} or hash>.dll")
            found += hits
        props = [
            ("source", "tools/notices_vtk.py"),
            ("vendored-by", f"vtk {notices_vtk.VTK_VERSION} (wheel in vtk.libs)"),
        ]
        if lib.compiled_into:
            props.append(("compiled-into", ", ".join(lib.compiled_into)))
        if lib.version_source:
            props.append(("version-source", lib.version_source))
        if lib.todo:
            props.append(("todo", lib.todo))
        if not checked:
            props.append(
                (
                    "version-withheld",
                    f"inventory has vtk {wheel}, notices checked for {notices_vtk.VTK_VERSION}",
                )
            )
        result.append(
            _library(
                f"native:vtk:{lib.name}",
                lib.name,
                _usable_version(lib.version) if checked else None,
                lib.license_name,
                found,
                props,
            )
        )
    return result


def ocp_components(files: list[Entry], missing: list[str]) -> list[dict[str, Any]]:
    """Libraries of ``cadquery_ocp_novtk.libs``, from ``notices_ocp.COMPONENTS``."""
    wheel = _owner_version(files, notices_ocp.WHEEL)
    checked = wheel == notices_ocp.WHEEL_VERSION
    result = []
    for comp in notices_ocp.COMPONENTS:
        found: list[Entry] = []
        for dll in comp.dlls:
            hits = [
                f
                for f in _by_dll(files, dll, DELVEWHEEL_HASH)
                if f"{notices_ocp.LIBS_DIRNAME}/" in f["path"]
            ]
            if not hits:
                missing.append(f"{comp.name}: {dll}-<hash>.dll")
            found += hits
        carriers: list[Entry] = []
        if comp.compiled_into:
            # No DLL of its own: check that the file it is compiled into is in the bundle.
            # Reported as a property, not nested: such a DLL is also a DLL entry elsewhere.
            carriers = _find_carrier(files, comp.compiled_into)
            if not carriers:
                missing.append(f"{comp.name}: {comp.compiled_into}{CARRIER_SUFFIX}")
        props = [
            ("source", "tools/notices_ocp.py"),
            (
                "bundled-in",
                f"{comp.compiled_into or notices_ocp.LIBS_DIRNAME} of {notices_ocp.WHEEL} "
                f"{notices_ocp.WHEEL_VERSION}",
            ),
            ("version-source", comp.version_source),
            ("license-source", comp.license_source),
        ]
        props += [("compiled-into-file", f["path"]) for f in carriers]
        if comp.conda_license:
            props.append(("conda-forge-license", comp.conda_license))
        if comp.remark:
            props.append(("remark", comp.remark))
        if not checked:
            props.append(
                (
                    "version-withheld",
                    f"inventory has {notices_ocp.WHEEL} {wheel}, notices "
                    f"checked for {notices_ocp.WHEEL_VERSION}",
                )
            )
        result.append(
            _library(
                f"native:ocp:{comp.name}",
                comp.name,
                _usable_version(comp.version) if checked else None,
                comp.license_expression,
                found,
                props,
            )
        )
    return result


def _find_exact(files: list[Entry], rel: str) -> list[Entry]:
    """The inventory file at ``_internal/<rel>`` (case-insensitive)."""
    wanted = f"_internal/{rel}".lower()
    return [f for f in files if str(f["path"]).lower() == wanted]


def qt_components(files: list[Entry], missing: list[str]) -> list[dict[str, Any]]:
    """Qt 6 units, their third-party code and opengl32sw.dll, from ``notices_qt``."""
    wheel = _owner_version(files, "pyside6-essentials")
    checked = wheel == notices_qt.PYSIDE6_VERSION
    withheld = (
        []
        if checked
        else [
            (
                "version-withheld",
                f"inventory has PySide6_Essentials {wheel}, notices checked for "
                f"{notices_qt.PYSIDE6_VERSION}",
            )
        ]
    )
    result = []
    used: dict[str, list[str]] = {}
    for unit in notices_qt.UNITS:
        found: list[Entry] = []
        for rel in unit.files:
            hits = _find_exact(files, rel)
            if not hits:
                missing.append(f"Qt 6 - {unit.name}: {rel}")
            found += hits
        for key in unit.third_party:
            used.setdefault(key, []).append(unit.name)
        props = [
            ("source", "tools/notices_qt.py"),
            ("license-source", f"SPDX-License-Identifier of {unit.spdx_source}"),
            *withheld,
        ]
        result.append(
            _library(
                f"native:qt:unit:{unit.name}",
                f"Qt 6 - {unit.name}",
                notices_qt.QT_VERSION if checked else None,
                unit.spdx,
                found,
                props,
            )
        )
    for key, unit_names in used.items():
        tp = {t.key: t for t in notices_qt.THIRD_PARTY}[key]
        version = None if tp.version == "unversioned" or not checked else tp.version
        result.append(
            _library(
                f"native:qt:third-party:{key}",
                tp.name,
                version,
                tp.license_id,
                [],
                [
                    ("source", "tools/notices_qt.py"),
                    ("attribution", tp.source),
                    ("used-in", ", ".join(unit_names)),
                    ("usage", tp.usage),
                    *withheld,
                ],
            )
        )
    gl_files = _find_exact(files, notices_qt.OPENGL32SW)
    if not gl_files:
        missing.append(f"Mesa llvmpipe: {notices_qt.OPENGL32SW}")
    for index, tp in enumerate(notices_qt.OPENGL32SW_COMPONENTS):
        props = [
            ("source", "tools/notices_qt.py"),
            ("attribution", tp.source),
            ("remark", tp.remark),
            ("linked-into", notices_qt.OPENGL32SW),
            *withheld,
        ]
        result.append(
            _library(
                f"native:qt:opengl32sw:{tp.key}",
                tp.name,
                tp.version if checked else None,
                tp.license_id,
                gl_files if index == 0 else [],  # one file component only, under the first
                props,
            )
        )
    return result


def native_components(files: list[Entry], missing: list[str]) -> list[dict[str, Any]]:
    """Our own extension module and the libraries of ``notices_native`` compiled into it."""
    found = [f for f in files if notices_native.MODULE_PATH.fullmatch(f["path"])]
    if not found:
        missing.append(f"{OWN_NATIVE}: {notices_native.MODULE_LABEL}{CARRIER_SUFFIX}")
    result = [
        _library(
            f"native:own:{OWN_NATIVE}",
            OWN_NATIVE,
            _owner_version(found, OWN_NATIVE),
            OWN_LICENSE,
            found,
            [
                ("source", "native binaries inventory"),
                ("own", "true"),
                ("license-source", "packages/mrf-native/pyproject.toml"),
            ],
            "Extension module of mrFOUNDRY itself, not a third-party component.",
        )
    ]
    for comp in notices_native.COMPONENTS:
        props = [
            ("source", "tools/notices_native.py"),
            ("compiled-into", notices_native.MODULE_LABEL),
            ("license-source", comp.license_url),
            ("remark", comp.remark),
        ]
        props += [("compiled-into-file", f["path"]) for f in found]
        result.append(
            _library(
                f"native:own:{OWN_NATIVE}:{comp.name}",
                comp.name,
                comp.version,
                comp.license_expression,
                [],
                props,
            )
        )
    return result


def h5py_files(files: list[Entry]) -> list[Entry]:
    """The native files of the h5py wheel: owned by h5py, or in one of its folders."""
    folders = tuple(f"_internal/{folder}/" for folder in notices_h5py.FOLDERS)
    return [
        f
        for f in files
        if str(f["owner"]).lower().startswith("h5py ") or f["path"].lower().startswith(folders)
    ]


def h5py_components(files: list[Entry], missing: list[str]) -> list[dict[str, Any]]:
    """Libraries of the h5py wheel, from ``notices_h5py.LIBRARIES``; none without h5py."""
    own = h5py_files(files)
    if not own:
        return []
    windows = any(f["path"].lower().endswith((".pyd", ".dll")) for f in own)
    wheel = _owner_version(own, "h5py")
    checked = wheel == notices_h5py.H5PY_VERSION
    result = []
    for lib in notices_h5py.LIBRARIES:
        if not (lib.compiled_into or (lib.windows if windows else lib.linux)):
            continue  # not in the wheel of this platform
        names = [(f, f["path"].rsplit("/", 1)[-1]) for f in own]
        found = [f for f, name in names if lib.holds(name)]
        carriers = [f for f, name in names if lib.is_compiled_into(name)]
        if not found and not carriers:
            pattern = lib.compiled_into or (lib.windows if windows else lib.linux)
            missing.append(f"{lib.name}: {pattern}{CARRIER_SUFFIX if lib.compiled_into else ''}")
        source = notices_h5py.SOURCES[lib.text]
        props = [
            ("source", "tools/notices_h5py.py"),
            ("bundled-in", f"h5py {notices_h5py.H5PY_VERSION} (wheel)"),
            ("version-source", lib.version_source),
            ("license-source", source.url),
        ]
        props += [("compiled-into-file", f["path"]) for f in carriers]
        if not checked:
            props.append(
                (
                    "version-withheld",
                    f"inventory has h5py {wheel}, notices checked for {notices_h5py.H5PY_VERSION}",
                )
            )
        result.append(
            _library(
                f"native:h5py:{lib.name}",
                lib.name,
                _usable_version(lib.version) if checked else None,
                lib.license_name,
                found,
                props,
            )
        )
    return result


def unmapped_h5py_libraries(files: list[Entry]) -> list[str]:
    """Libraries of the h5py wheel without an entry in ``notices_h5py`` (an error in ``main``)."""
    unmapped: list[str] = notices_h5py.unmapped_libraries(f["path"] for f in h5py_files(files))
    return unmapped


# One line per notices module: add its function here, with the same (files, missing)
# signature as the others.
SOURCES: tuple[Callable[[list[Entry], list[str]], list[dict[str, Any]]], ...] = (
    vtk_components,
    ocp_components,
    qt_components,
    native_components,
    h5py_components,
)


def runtime_components(files: list[Entry]) -> list[dict[str, Any]]:
    """CPython and the MSVC runtime DLLs: files only, no version (the inventory has none)."""
    msvc = [f for f in files if MSVC_RE.match(f["path"].rsplit("/", 1)[-1])]
    cpython = [f for f in files if CPYTHON_RE.match(f["path"].rsplit("/", 1)[-1])]
    result = []
    if cpython:
        result.append(
            _library(
                "native:cpython",
                "CPython",
                None,
                None,
                cpython,
                [
                    ("source", "native binaries inventory"),
                    ("version-source", "none: the inventory has no version resource"),
                ],
            )
        )
    if msvc:
        elsewhere = "; ".join(f"{k}: {v}" for k, v in notices_ocp.COVERED_ELSEWHERE.items())
        result.append(
            _library(
                "native:msvc-runtime",
                "Microsoft Visual C++ Runtime",
                None,
                None,
                msvc,
                [
                    ("source", "native binaries inventory"),
                    ("version-source", "none: the inventory has no version resource"),
                    ("ocp-notices-say", elsewhere),
                ],
            )
        )
    return result


def unattributed_files(files: list[Entry], claimed: set[str]) -> list[dict[str, Any]]:
    """Files with no owning distribution that no entry above holds: listed with their hash."""
    return [_file_component(f) for f in files if f["owner"] in UNOWNED and f["path"] not in claimed]


def is_missing_carrier(item: str) -> bool:
    """True for a ``missing`` entry of a ``compiled_into`` carrier (a hard error in ``main``)."""
    return item.endswith(CARRIER_SUFFIX)


def _claimed(components: Iterable[dict[str, Any]]) -> set[str]:
    return {
        c["name"] for comp in components for c in comp.get("components", []) if c["type"] == "file"
    }


def build_bom(files: list[Entry]) -> tuple[dict[str, Any], list[str]]:
    missing: list[str] = []
    components: list[dict[str, Any]] = []
    for source in SOURCES:
        components += source(files, missing)
    components += runtime_components(files)
    components += unattributed_files(files, _claimed(components))
    bom = {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "version": 1,
        "metadata": {
            "tools": {"components": [{"type": "application", "name": "tools/sbom_native.py"}]},
            "properties": [
                {
                    "name": f"{PROP}scope",
                    "value": "native components of the onedir bundle that the uv.lock SBOM "
                    "does not list; a supplement, not a replacement",
                },
                {"name": f"{PROP}inventory-files", "value": str(len(files))},
            ],
        },
        "components": components,
    }
    return bom, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("inventory", type=Path, help="native-binaries.json")
    parser.add_argument("output", type=Path, help="CycloneDX JSON file to write")
    args = parser.parse_args(argv)
    if not args.inventory.is_file():
        print(f"error: {args.inventory}: not a file", file=sys.stderr)
        return 1
    try:
        inventory = load_inventory(args.inventory)
    except InventoryError as error:
        print(f"error: {args.inventory}: {error}", file=sys.stderr)
        return 1
    bom, missing = build_bom(inventory)
    try:
        args.output.write_text(json.dumps(bom, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"error: {args.output}: {error.strerror or error}", file=sys.stderr)
        return 1
    libs = [c for c in bom["components"] if c["type"] == "library"]
    files = [c for c in bom["components"] if c["type"] == "file"]
    nested = sum(len(c.get("components", [])) for c in libs)
    print(
        f"{len(libs)} libraries ({nested} files nested), {len(files)} unattributed files, "
        f"written to {args.output}"
    )
    # A missing carrier means the SBOM claims a component that the bundle no longer holds: an
    # error (exit 1). Other missing entries (an absent DLL or Qt .qm catalog) stay warnings.
    carriers = [item for item in missing if is_missing_carrier(item)]
    for item in missing:
        if not is_missing_carrier(item):
            print(f"warning: not in the inventory: {item}", file=sys.stderr)
    for item in carriers:
        print(f"error: compiled-into file not in the inventory: {item}", file=sys.stderr)
    unmapped = unmapped_h5py_libraries(inventory)
    for path in unmapped:
        print(
            f"error: library of the h5py wheel without an entry in tools/notices_h5py.py: {path}",
            file=sys.stderr,
        )
    return 1 if carriers or unmapped else 0


if __name__ == "__main__":
    sys.exit(main())
