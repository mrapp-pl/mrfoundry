"""Tests for ``tools/notices_h5py.py`` and its use in the notices, SBOM and bundle tools.

h5py does not have to be installed: the file names are those of the two h5py 3.16.0 wheels.
"""

import hashlib
import importlib.util
import json
import re
import sys
import tomllib
from email.message import Message
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

TOOLS = Path(__file__).resolve().parents[1]
WINDOWS_FILES = ["h5py/hdf5.dll", "h5py/hdf5_hl.dll", "h5py/z.dll"]
WINDOWS_MODULES = ["h5py/h5z.cp313-win_amd64.pyd", "h5py/_conv.cp313-win_amd64.pyd"]
LINUX_FILES = [
    "h5py.libs/libaec-a27cf049.so.0.1.4",
    "h5py.libs/libhdf5-9e18f0c6.so.320.0.0",
    "h5py.libs/libhdf5_hl-69da89c9.so.320.0.0",
    "h5py.libs/libsz-c6be10dd.so.2.0.1",
]
LINUX_MODULES = [
    "h5py/h5z.cpython-313-x86_64-linux-gnu.so",
    "h5py/_conv.cpython-313-x86_64-linux-gnu.so",
]
HDF5 = "HDF5 (in the h5py wheel)"
UTHASH = "uthash (header-only code in HDF5, in the h5py wheel)"
ZLIB = "zlib (in the h5py wheel)"
LIBAEC = "libaec (in the h5py wheel)"
LZF = "LibLZF (compiled into h5py)"
PLATFORMS = [
    pytest.param(WINDOWS_FILES, WINDOWS_MODULES, [HDF5, UTHASH, ZLIB, LZF], id="windows"),
    pytest.param(LINUX_FILES, LINUX_MODULES, [HDF5, UTHASH, LIBAEC, LZF], id="linux"),
]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def h5py() -> ModuleType:
    return _load("notices_h5py")


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load("third_party_licenses")


@pytest.fixture(scope="module")
def sbom() -> ModuleType:
    return _load("sbom_native")


@pytest.fixture(scope="module")
def bundle_tool() -> ModuleType:
    return _load("check_bundle_notices")


def test_texts_are_the_upstream_files(h5py: ModuleType) -> None:
    used = [lib.text for lib in h5py.LIBRARIES]
    assert len(used) == len(set(used))
    assert set(used) == set(h5py.SOURCES) == set(h5py.TEXTS)
    for key, source in h5py.SOURCES.items():
        data = h5py.TEXTS[key].encode("utf-8")
        assert hashlib.sha256(data).hexdigest() == source.text_sha256, key
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        # An excerpt is only the first comment, so its blob differs from the one of the file.
        assert (blob == source.blob_sha1) is not source.excerpt, key
        assert re.fullmatch(r"[0-9a-f]{40}", source.commit), key
        assert source.url == f"{source.repository}/blob/{source.ref}/{source.path}"


def test_the_locked_h5py_is_the_one_the_notices_describe(h5py: ModuleType) -> None:
    lock = tomllib.loads((TOOLS.parent / "uv.lock").read_text(encoding="utf-8"))
    for package in (p for p in lock["package"] if p["name"] == "h5py"):  # none before #2440
        assert package["version"] == h5py.H5PY_VERSION
        locked = {w["url"].rsplit("/", 1)[-1]: w["hash"] for w in package["wheels"]}
        for name, digest in h5py.WHEEL_SHA256.items():
            assert locked[name] == f"sha256:{digest}"


@pytest.mark.parametrize(("files", "modules", "names"), PLATFORMS)
def test_every_library_of_the_wheels_is_mapped(
    h5py: ModuleType, files: list[str], modules: list[str], names: list[str]
) -> None:
    assert h5py.unmapped_libraries(files + modules) == []
    assert [lib.name for lib in h5py.libraries_in(files + modules)] == names
    for file in files:
        holders = [lib for lib in h5py.LIBRARIES if lib.holds(file.rsplit("/", 1)[-1])]
        assert len(holders) == 1, file


@pytest.mark.parametrize(
    "path",
    [
        "h5py/szip.dll",
        "h5py/zlib1.dll",
        "h5py/hdf5_tools.dll",
        "h5py/libextra.so",
        "h5py.libs/libz-01234567.so.1.3.2",
    ],
)
def test_an_unknown_library_is_unmapped(h5py: ModuleType, path: str) -> None:
    assert h5py.unmapped_libraries([*WINDOWS_FILES, path, "h5py/version.py"]) == [path]


@pytest.mark.parametrize(
    ("windows", "names"), [(p.values[2] is PLATFORMS[0].values[2], p.values[2]) for p in PLATFORMS]
)
def test_notices_of_each_platform(
    h5py: ModuleType, tool: ModuleType, tmp_path: Path, windows: bool, names: list[str]
) -> None:
    notices = h5py.h5py_notices(tool, h5py.H5PY_VERSION, windows)
    assert [n.name for n in notices] == names
    text = tool.render_notices(notices)
    for lib, notice in zip(
        [lib for lib in h5py.LIBRARIES if lib.name in names], notices, strict=True
    ):
        source = h5py.SOURCES[lib.text]
        assert h5py.TEXTS[lib.text].rstrip() in text
        assert source.url in notice.note
        assert source.commit in notice.note
        assert "the installed h5py" not in notice.note
    tool.write_output(notices, tmp_path / "out")
    assert tool.check_output(notices, tmp_path / "out") == []


def test_notices_flag_another_h5py_version(h5py: ModuleType, tool: ModuleType) -> None:
    for notice in h5py.h5py_notices(tool, "9.9.9", True):
        assert notice.note.startswith("TODO(source): the installed h5py is 9.9.9, not ")


def _dist(name: str, version: str) -> SimpleNamespace:
    metadata = Message()
    metadata["Name"] = name
    metadata["Version"] = version
    return SimpleNamespace(metadata=metadata, version=version, files=None)


@pytest.mark.parametrize(
    ("platform", "names"), [("win32", PLATFORMS[0].values[2]), ("linux", PLATFORMS[1].values[2])]
)
def test_collect_notices_lists_them_only_when_the_app_depends_on_h5py(
    h5py: ModuleType,
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    names: list[str],
) -> None:
    ours = {lib.name for lib in h5py.LIBRARIES}
    dists = [_dist("numpy", "2.5.5")]
    monkeypatch.setattr(tool, "runtime_closure", lambda root: (list(dists), []))
    monkeypatch.setattr(tool, "runtime_notices", lambda: ([], []))
    monkeypatch.setattr(
        tool,
        "collect_notice",
        lambda d: tool.PackageNotice(d.metadata["Name"], d.version, None, None, [], None),
    )
    monkeypatch.setattr(sys, "platform", platform)
    without, _ = tool.collect_notices()
    assert [n.name for n in without] == ["numpy"]
    dists.append(_dist("h5py", h5py.H5PY_VERSION))
    found, _ = tool.collect_notices()
    assert {n.name for n in found} & ours == set(names)


def _entry(path: str, owner: str = "h5py 3.16.0") -> dict[str, Any]:
    return {"path": f"_internal/{path}", "size": 1, "sha256": "ab" * 32, "owner": owner}


def _ours(bom: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["name"]: c for c in bom["components"] if c["bom-ref"].startswith("native:h5py:")}


@pytest.mark.parametrize(("files", "modules", "names"), PLATFORMS)
def test_sbom_maps_the_libraries(
    h5py: ModuleType, sbom: ModuleType, files: list[str], modules: list[str], names: list[str]
) -> None:
    entries = [_entry(p) for p in files + modules]
    bom, missing = sbom.build_bom(entries)
    found = _ours(bom)
    assert list(found) == names
    assert not [m for m in missing if m.startswith(tuple(names))]
    nested = [f["name"] for c in found.values() for f in c.get("components", [])]
    assert sorted(nested) == sorted(f"_internal/{p}" for p in files)
    assert found[HDF5]["version"] == "2.0.0"
    assert "version" not in found[LZF]  # TODO(source) in the notices
    for name in (UTHASH, LZF):
        props = [p["name"] for p in found[name]["properties"]]
        assert "mrfoundry:compiled-into-file" in props
    assert sbom.unmapped_h5py_libraries(entries) == []


def test_sbom_without_h5py_has_no_h5py_entry(sbom: ModuleType) -> None:
    bom, missing = sbom.build_bom([_entry("numpy/_x.pyd", "numpy 2.5.5")])
    assert _ours(bom) == {}
    assert not [m for m in missing if "h5py" in m]


def test_sbom_withholds_versions_of_another_wheel(sbom: ModuleType) -> None:
    bom, _ = sbom.build_bom([_entry(p, "h5py 9.9.9") for p in WINDOWS_FILES])
    assert all("version" not in c for c in _ours(bom).values())


def test_sbom_names_a_library_that_is_missing(sbom: ModuleType) -> None:
    _, missing = sbom.build_bom([_entry(p) for p in ["h5py/hdf5.dll", *WINDOWS_MODULES]])
    assert [m for m in missing if "h5py" in m] == [rf"{ZLIB}: z\.dll"]


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        ("h5py/szip.dll", "h5py 3.16.0"),
        ("h5py/szip.dll", "(none)"),  # found by its folder
        ("szip.dll", "h5py 3.16.0"),  # moved by PyInstaller, found by its owner
    ],
)
def test_sbom_cli_fails_on_an_unmapped_library(
    sbom: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    path: str,
    owner: str,
) -> None:
    monkeypatch.setattr(sbom, "SOURCES", (sbom.h5py_components,))  # no carrier errors of others
    inventory = tmp_path / "native-binaries.json"

    def run(entries: list[dict[str, Any]]) -> int:
        groups = [{"owner": e["owner"], "files": [e]} for e in entries]
        inventory.write_text(json.dumps({"groups": groups}), encoding="utf-8")
        code: int = sbom.main([str(inventory), str(tmp_path / "out.json")])
        return code

    known = [_entry(p) for p in WINDOWS_FILES + WINDOWS_MODULES]
    assert run(known) == 0
    assert capsys.readouterr().err == ""
    assert run([*known, _entry(path, owner)]) == 1
    assert capsys.readouterr().err == (
        "error: library of the h5py wheel without an entry in tools/notices_h5py.py: "
        f"_internal/{path}\n"
    )


@pytest.mark.parametrize(("files", "modules", "names"), PLATFORMS)
def test_bundle_check_wants_a_line_per_library(
    h5py: ModuleType,
    bundle_tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: list[str],
    modules: list[str],
    names: list[str],
) -> None:
    internal = tmp_path / "_internal"
    for path in files + modules:
        (internal / path).parent.mkdir(parents=True, exist_ok=True)
        (internal / path).touch()
    (tmp_path / "licenses").mkdir()
    notices = tmp_path / bundle_tool.NOTICES_RELATIVE
    monkeypatch.setattr(
        bundle_tool, "installed_distributions", lambda: {"h5py": [("h5py", "3.16.0")]}
    )
    monkeypatch.setattr(bundle_tool.packages_tool, "find_executables", lambda bundle: ([], []))

    # The line of the distribution alone was enough before.
    notices.write_text("h5py 3.16.0\n", encoding="utf-8")
    problems = bundle_tool.check_bundle(tmp_path)
    assert [p.split(" is in the bundle")[0] for p in problems] == [
        f"{lib.name} {lib.version}" for lib in h5py.LIBRARIES if lib.name in names
    ]

    lines = [f"{lib.name} {lib.version}" for lib in h5py.LIBRARIES]
    notices.write_text("\n".join(["h5py 3.16.0", *lines]), encoding="utf-8")
    assert bundle_tool.check_bundle(tmp_path) == []

    (internal / "h5py" / "szip.dll").touch()
    assert bundle_tool.check_bundle(tmp_path) == [
        "h5py/szip.dll is a library of the h5py wheel without an entry in tools/notices_h5py.py"
    ]
