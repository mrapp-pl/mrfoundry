"""Tests for ``tools/sbom_native.py``, on a synthetic inventory (no bundle needed)."""

import importlib.util
import json
import sys
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOLS = Path(__file__).resolve().parents[1]
SHA = "ab" * 32
OWN_MODULE = "_internal/mrfoundry/native/_native.cp313-win_amd64.pyd"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sbom_native", TOOLS / "sbom_native.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sbom() -> ModuleType:
    return _load()


def _entry(path: str, owner: str) -> dict[str, Any]:
    return {"path": path, "size": 10, "sha256": SHA, "owner": owner, "match": "path"}


def _inventory(sbom: ModuleType, vtk_version: str | None = None) -> list[dict[str, Any]]:
    vtk = sbom.notices_vtk
    ocp = sbom.notices_ocp
    vtk_owner = f"vtk {vtk_version or vtk.VTK_VERSION}"
    first_vtk = next(lib for lib in vtk.LIBRARIES if lib.dlls)
    first_ocp = next(c for c in ocp.COMPONENTS if c.dlls)
    return [
        _entry(f"_internal/vtk.libs/{first_vtk.dlls[0]}-{vtk.VTK_VERSION}.dll", vtk_owner),
        _entry(
            f"_internal/{ocp.LIBS_DIRNAME}/{first_ocp.dlls[0]}-{'0' * 32}.dll",
            f"{ocp.WHEEL} {ocp.WHEEL_VERSION}",
        ),
        _entry("_internal/python313.dll", "(none)"),
        _entry("_internal/VCRUNTIME140.dll", "(ambiguous)"),
        _entry(f"_internal/{ocp.LIBS_DIRNAME}/msvcp140-{'1' * 32}.dll", f"{ocp.WHEEL} 1"),
        _entry("_internal/libffi-8.dll", "(none)"),
        _entry("_internal/numpy/_core/_x.pyd", "numpy 2.5.5"),
    ]


def _walk(components: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for c in components:
        out.append(c)
        out += _walk(c.get("components", []))
    return out


def test_bom_has_native_libraries_runtime_and_hashes(sbom: ModuleType) -> None:
    bom, missing = sbom.build_bom(_inventory(sbom))
    assert bom["bomFormat"] == "CycloneDX"
    top = {c["name"]: c for c in bom["components"]}
    assert "CPython" in top
    assert "Microsoft Visual C++ Runtime" in top
    msvc_files = [c["name"] for c in top["Microsoft Visual C++ Runtime"]["components"]]
    assert any("VCRUNTIME140.dll" in n for n in msvc_files)
    assert any("msvcp140" in n for n in msvc_files)
    files = [c for c in _walk(bom["components"]) if c["type"] == "file"]
    assert files
    assert all(f["hashes"] == [{"alg": "SHA-256", "content": SHA}] for f in files)
    assert missing  # all other notices DLLs are absent from the synthetic inventory


def test_unowned_leftovers_are_listed_and_owned_files_are_not(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_inventory(sbom))
    flat = [c["name"] for c in bom["components"] if c["type"] == "file"]
    assert flat == ["_internal/libffi-8.dll"]
    names = [c["name"] for c in _walk(bom["components"])]
    assert "_internal/numpy/_core/_x.pyd" not in names  # numpy is in the uv.lock SBOM


def test_bom_refs_are_unique(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_inventory(sbom))
    refs = [c["bom-ref"] for c in _walk(bom["components"])]
    assert len(refs) == len(set(refs))


def test_versions_only_from_notices(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_inventory(sbom))
    by_name = {c["name"]: c for c in bom["components"]}
    assert "version" not in by_name["CPython"]
    assert "version" not in by_name["Microsoft Visual C++ Runtime"]
    unknown = [
        lib
        for lib in sbom.notices_vtk.LIBRARIES
        if "TODO" in lib.version or lib.version.startswith("unknown")
    ]
    assert unknown, "the VTK notices have a library without a version"
    for lib in unknown:
        assert "version" not in by_name[lib.name]
    assert by_name["CGNS (vendored by VTK)"]["version"] == "4.5.2"


def test_version_is_withheld_when_the_wheel_differs(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_inventory(sbom, vtk_version="0.0.1"))
    vtk_entries = [c for c in bom["components"] if c["bom-ref"].startswith("native:vtk:")]
    assert vtk_entries
    assert all("version" not in c for c in vtk_entries)
    assert any(p["name"].endswith("version-withheld") for c in vtk_entries for p in c["properties"])


def test_license_is_only_the_stated_name(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_inventory(sbom))
    for c in bom["components"]:
        for lic in c.get("licenses", []):
            assert set(lic) == {"license"}
            assert set(lic["license"]) == {"name"}


def _qt_inventory(sbom: ModuleType, pyside: str | None = None) -> list[dict[str, Any]]:
    qt = sbom.notices_qt
    owner = f"PySide6_Essentials {pyside or qt.PYSIDE6_VERSION}"
    unit = next(u for u in qt.UNITS if u.name == "Qt Core")
    return [
        *(_entry(f"_internal/{rel}", owner) for rel in unit.files),
        _entry(f"_internal/{qt.OPENGL32SW}", owner),
    ]


def test_qt_units_third_party_and_opengl32sw(sbom: ModuleType) -> None:
    bom, missing = sbom.build_bom(_inventory(sbom) + _qt_inventory(sbom))
    by_name = {c["name"]: c for c in bom["components"]}
    core = by_name["Qt 6 - Qt Core"]
    assert core["version"] == sbom.notices_qt.QT_VERSION
    assert sorted(f["name"] for f in core["components"]) == sorted(
        f"_internal/{rel}"
        for rel in next(u for u in sbom.notices_qt.UNITS if u.name == "Qt Core").files
    )
    assert core["licenses"] == [{"license": {"name": sbom.notices_qt.UNITS[1].spdx}}]
    assert any(c["bom-ref"].startswith("native:qt:third-party:") for c in bom["components"])
    mesa = by_name["Mesa llvmpipe (opengl32sw.dll)"]
    assert [f["name"] for f in mesa["components"]] == ["_internal/PySide6/opengl32sw.dll"]
    assert "components" not in by_name["LLVM (in opengl32sw.dll)"]
    assert any("Qt 6 - Qt SVG" in m for m in missing)
    refs = [c["bom-ref"] for c in _walk(bom["components"])]
    assert len(refs) == len(set(refs))


def test_qt_unversioned_third_party_has_no_version(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_qt_inventory(sbom))
    unversioned = {t.key for t in sbom.notices_qt.THIRD_PARTY if t.version == "unversioned"}
    assert unversioned
    for c in bom["components"]:
        key = c["bom-ref"].removeprefix("native:qt:third-party:")
        if key in unversioned:
            assert "version" not in c


def test_qt_version_withheld_when_pyside_differs(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom(_qt_inventory(sbom, pyside="0.0.1"))
    qt_entries = [c for c in bom["components"] if c["bom-ref"].startswith("native:qt:")]
    assert qt_entries
    assert all("version" not in c for c in qt_entries)


def _write_inventory(path: Path, entries: list[dict[str, Any]]) -> None:
    groups: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        groups.setdefault(str(e["owner"]), []).append({k: v for k, v in e.items() if k != "owner"})
    path.write_text(
        json.dumps({"groups": [{"owner": o, "files": f} for o, f in groups.items()]}),
        encoding="utf-8",
    )


def _carrier_entries(sbom: ModuleType) -> list[dict[str, Any]]:
    owner = f"{sbom.notices_ocp.WHEEL} {sbom.notices_ocp.WHEEL_VERSION}"
    ocp = [_entry(p, owner) for p in _carrier_rel(sbom).values()]
    return [*ocp, _entry(OWN_MODULE, "mrf-native 0.0.0")]


def test_cli_writes_the_file_and_warns(
    sbom: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = tmp_path / "native-binaries.json"
    # With the carriers present only warnings remain (absent DLLs).
    _write_inventory(inventory, _inventory(sbom) + _carrier_entries(sbom))
    out = tmp_path / "sbom.cdx.json"
    assert sbom.main([str(inventory), str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["specVersion"] == sbom.SPEC_VERSION
    assert "not in the inventory" in capsys.readouterr().err
    assert sbom.main([str(tmp_path / "missing.json"), str(out)]) == 1


@pytest.mark.parametrize(
    "file_name",
    [
        "openxr_loader-{vtk}.dll",  # <stem>-<vtk version>
        "openxr_loader-47d29b2f0e7df7fb367af5ce36fd428d.dll",  # delvewheel content hash
    ],
)
def test_vtk_dll_matches_version_and_delvewheel_hash_names(
    sbom: ModuleType, file_name: str
) -> None:
    vtk = sbom.notices_vtk
    path = "_internal/vtk.libs/" + file_name.format(vtk=vtk.VTK_VERSION)
    bom, missing = sbom.build_bom([_entry(path, f"vtk {vtk.VTK_VERSION}")])
    xr = next(c for c in bom["components"] if c["name"] == "OpenXR Loader (in vtk.libs)")
    assert [f["name"] for f in xr["components"]] == [path]
    assert not any("OpenXR" in m for m in missing)


def test_vtk_dll_outside_vtk_libs_or_with_other_suffix_does_not_match(sbom: ModuleType) -> None:
    owner = f"vtk {sbom.notices_vtk.VTK_VERSION}"
    inv = [
        _entry("_internal/other/openxr_loader-47d29b2f0e7df7fb367af5ce36fd428d.dll", owner),
        _entry("_internal/vtk.libs/openxr_loader-1.2.3.dll", owner),
    ]
    bom, missing = sbom.build_bom(inv)
    xr = next(c for c in bom["components"] if c["name"] == "OpenXR Loader (in vtk.libs)")
    assert "components" not in xr
    assert any("OpenXR" in m for m in missing)


def _carrier_rel(sbom: ModuleType) -> dict[str, str]:
    """Component name -> bundle path of its ``compiled_into`` carrier (hash filled in)."""
    return {
        c.name: f"_internal/{c.compiled_into.replace('<hash>', '0' * 32)}"
        for c in sbom.notices_ocp.COMPONENTS
        if c.compiled_into and not c.dlls
    }


def _props(sbom: ModuleType, bom: dict[str, Any], name: str) -> list[tuple[str, str]]:
    lib = next(c for c in bom["components"] if c["bom-ref"] == f"native:ocp:{name}")
    return [(p["name"], p["value"]) for p in lib["properties"]]


def test_compiled_into_carriers_present_are_found(sbom: ModuleType) -> None:
    owner = f"{sbom.notices_ocp.WHEEL} {sbom.notices_ocp.WHEEL_VERSION}"
    carriers = _carrier_rel(sbom)
    assert len(carriers) >= 2  # pybind11 (.pyd) and RapidJSON (hashed DLL)
    bom, missing = sbom.build_bom([_entry(p, owner) for p in carriers.values()])
    for name, path in carriers.items():
        assert not any(m.startswith(f"{name}:") for m in missing)
        assert (sbom.PROP + "compiled-into-file", path) in _props(sbom, bom, name)
    refs = [c["bom-ref"] for c in _walk(bom["components"])]
    assert len(refs) == len(set(refs))


def test_compiled_into_carrier_removed_is_missing(sbom: ModuleType) -> None:
    owner = f"{sbom.notices_ocp.WHEEL} {sbom.notices_ocp.WHEEL_VERSION}"
    carriers = _carrier_rel(sbom)
    for name, removed in carriers.items():
        rest = [_entry(p, owner) for p in carriers.values() if p != removed]
        bom, missing = sbom.build_bom(rest)
        assert any(m.startswith(f"{name}:") and "compiled into" in m for m in missing)
        assert not any(k.endswith("compiled-into-file") for k, _ in _props(sbom, bom, name))


def test_carrier_hash_placeholder_needs_a_32_hex_hash(sbom: ModuleType) -> None:
    rel = f"{sbom.notices_ocp.LIBS_DIRNAME}/TKDEGLTF-<hash>.dll"
    good = _entry(f"_internal/{rel.replace('<hash>', 'a' * 32)}", "x")
    bad = _entry(f"_internal/{rel.replace('<hash>', 'zz')}", "x")
    assert sbom._find_carrier([good, bad], rel) == [good]


def test_cli_fails_when_a_carrier_is_missing_but_still_writes_the_file(
    sbom: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = tmp_path / "native-binaries.json"
    _write_inventory(inventory, _inventory(sbom))  # no carrier in the inventory
    out = tmp_path / "sbom.cdx.json"
    assert sbom.main([str(inventory), str(out)]) == 1
    assert out.is_file()
    err = capsys.readouterr().err
    assert "error: compiled-into file not in the inventory" in err
    for name in [*_carrier_rel(sbom), "mrf-native"]:
        assert f"error: compiled-into file not in the inventory: {name}:" in err


def test_qt_translations_in_the_inventory_are_found(sbom: ModuleType) -> None:
    qt = sbom.notices_qt
    owner = f"PySide6_Essentials {qt.PYSIDE6_VERSION}"
    qm = [
        _entry(f"_internal/PySide6/translations/{n}.qm", owner) for n in qt.QT_TRANSLATION_CATALOGS
    ]
    assert qm
    bom, missing = sbom.build_bom(_inventory(sbom) + _qt_inventory(sbom) + qm)
    assert not [m for m in missing if "translations" in m]
    unit = next(c for c in bom["components"] if c["name"].startswith("Qt 6 - Qt translations"))
    assert len(unit["components"]) == len(qm)
    # Absent from the inventory: still one warning per catalog.
    _, absent = sbom.build_bom(_inventory(sbom) + _qt_inventory(sbom))
    assert len([m for m in absent if "translations" in m]) == len(qm)


def test_cli_missing_dll_stays_a_warning(
    sbom: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = tmp_path / "native-binaries.json"
    _write_inventory(inventory, _carrier_entries(sbom))  # carriers only: every DLL is absent
    assert sbom.main([str(inventory), str(tmp_path / "sbom.cdx.json")]) == 0
    err = capsys.readouterr().err
    assert "warning: not in the inventory" in err
    assert "error:" not in err


def test_is_missing_carrier_only_matches_carrier_entries(sbom: ModuleType) -> None:
    assert sbom.is_missing_carrier(f"X: OCP.pyd{sbom.CARRIER_SUFFIX}")
    assert not sbom.is_missing_carrier("Qt 6 - Qt translations: qt_en.qm")
    assert not sbom.is_missing_carrier("X: TKDEGLTF-<hash>.dll")


def test_cli_summary_counts_nested_files_not_only_dlls(
    sbom: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The summary label counts every file nested in a library, Qt .qm catalogs included.
    qt = sbom.notices_qt
    owner = f"PySide6_Essentials {qt.PYSIDE6_VERSION}"
    qm = [
        _entry(f"_internal/PySide6/translations/{n}.qm", owner) for n in qt.QT_TRANSLATION_CATALOGS
    ]
    inventory = tmp_path / "native-binaries.json"
    _write_inventory(
        inventory, _inventory(sbom) + _qt_inventory(sbom) + qm + _carrier_entries(sbom)
    )
    assert sbom.main([str(inventory), str(tmp_path / "sbom.cdx.json")]) == 0
    out = capsys.readouterr().out
    bom, _ = sbom.build_bom(_inventory(sbom) + _qt_inventory(sbom) + qm + _carrier_entries(sbom))
    nested = sum(len(c.get("components", [])) for c in bom["components"] if c["type"] == "library")
    assert f"({nested} files nested)" in out
    assert "DLL files nested" not in out


def test_own_module_is_listed_as_ours_with_the_libraries_compiled_into_it(sbom: ModuleType) -> None:
    bom, missing = sbom.build_bom([_entry(OWN_MODULE, "mrf-native 1.2.3")])
    assert not any("mrf-native" in m for m in missing)
    top = {c["name"]: c for c in bom["components"]}
    own = top["mrf-native"]
    assert own["version"] == "1.2.3"  # from the inventory
    assert [c["name"] for c in own["components"]] == [OWN_MODULE]
    assert own["components"][0]["hashes"] == [{"alg": "SHA-256", "content": SHA}]
    assert {"name": f"{sbom.PROP}own", "value": "true"} in own["properties"]
    for lib in sbom.notices_native.COMPONENTS:
        assert top[lib.name]["version"] == lib.version
        assert top[lib.name]["licenses"] == [{"license": {"name": lib.license_expression}}]
        carrier = {"name": f"{sbom.PROP}compiled-into-file", "value": OWN_MODULE}
        assert carrier in top[lib.name]["properties"]


def test_own_license_is_the_one_mrf_native_declares(sbom: ModuleType) -> None:
    pyproject = TOOLS.parent / "packages" / "mrf-native" / "pyproject.toml"
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    assert (project["name"], project["license"]) == (sbom.OWN_NATIVE, sbom.OWN_LICENSE)


@pytest.mark.parametrize(
    "path",
    [
        "_internal/mrfoundry/native/__init__.py",
        "_internal/other/_native.cp313-win_amd64.pyd",
        "_internal/mrfoundry/native/_native_other.pyd",
    ],
)
def test_another_file_is_not_the_own_module(sbom: ModuleType, path: str) -> None:
    _, missing = sbom.build_bom([_entry(path, "mrf-native 0.0.0")])
    assert [m for m in missing if m.startswith("mrf-native:") and sbom.is_missing_carrier(m)]
