"""Tests for ``tools/native_binaries_inventory.py`` (fake bundles in ``tmp_path``)."""

import base64
import hashlib
import importlib.util
import json
import sys
from importlib.metadata import files
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "native_binaries_inventory.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("native_binaries_inventory", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


def _put(root: Path, rel: str, data: bytes) -> str:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def test_record_hash_to_hex(tool: ModuleType) -> None:
    digest = hashlib.sha256(b"abc")
    encoded = base64.urlsafe_b64encode(digest.digest()).rstrip(b"=").decode()
    assert tool.record_hash_to_hex(f"sha256={encoded}") == digest.hexdigest()
    assert tool.record_hash_to_hex("md5=abcd") is None
    assert tool.record_hash_to_hex("") is None


def test_owner_by_path_hash_name_none_and_ambiguous(tool: ModuleType, tmp_path: Path) -> None:
    bundle = tmp_path / "mrfoundry"
    h_ocp = _put(bundle, "_internal/OCP/OCP.pyd", b"ocp")
    h_moved = _put(bundle, "_internal/moved.dll", b"moved-by-pyinstaller")
    _put(bundle, "_internal/qt/Qt6Core.dll", b"qt")
    _put(bundle, "_internal/python313.dll", b"cpython")
    _put(bundle, "_internal/dup.dll", b"dup")
    _put(bundle, "_internal/readme.txt", b"not native")
    _put(bundle, "mrfoundry.exe", b"exe is not native-listed")
    dists = [
        tool.DistFiles("cadquery-ocp", "7.8", {"ocp/ocp.pyd": h_ocp, "x.libs/moved.dll": h_moved}),
        tool.DistFiles("PySide6", "6.9", {"pyside6/qt6core.dll": None}),
        tool.DistFiles("a", "1", {"a/dup.dll": "0" * 64}),
        tool.DistFiles("b", "2", {"b/dup.dll": "1" * 64}),
    ]
    found = {b.path: b for b in tool.build_inventory(bundle, dists)}
    assert set(found) == {
        "_internal/OCP/OCP.pyd",
        "_internal/moved.dll",
        "_internal/qt/Qt6Core.dll",
        "_internal/python313.dll",
        "_internal/dup.dll",
    }
    ocp = found["_internal/OCP/OCP.pyd"]
    assert (ocp.owner, ocp.match, ocp.sha256, ocp.size) == ("cadquery-ocp 7.8", "path", h_ocp, 3)
    moved = found["_internal/moved.dll"]
    assert (moved.owner, moved.match) == ("cadquery-ocp 7.8", "hash")
    qt = found["_internal/qt/Qt6Core.dll"]
    assert (qt.owner, qt.match) == ("PySide6 6.9", "name")
    assert found["_internal/python313.dll"].owner == tool.NO_OWNER
    dup = found["_internal/dup.dll"]
    assert dup.owner == tool.AMBIGUOUS
    assert dup.candidates == ["a 1", "b 2"]


def test_lists_the_qt_catalogs_with_their_owner(tool: ModuleType, tmp_path: Path) -> None:
    bundle = tmp_path / "b"
    h = _put(bundle, "_internal/PySide6/translations/qt_pl.qm", b"qm")
    _put(bundle, "_internal/mrfoundry/app/i18n/mrfoundry_pl.qm", b"app catalog, not Qt's")
    _put(bundle, "_internal/other/translations/qt_de.qm", b"elsewhere")
    dists = [tool.DistFiles("PySide6_Essentials", "6.12", {"pyside6/translations/qt_pl.qm": h})]
    (binary,) = tool.build_inventory(bundle, dists)
    assert binary.path == "_internal/PySide6/translations/qt_pl.qm"
    assert (binary.owner, binary.match) == ("PySide6_Essentials 6.12", "path")


def test_lists_versioned_linux_shared_libraries(tool: ModuleType, tmp_path: Path) -> None:
    bundle = tmp_path / "b"
    h_core = _put(bundle, "_internal/PySide6/Qt/lib/libQt6Core.so.6", b"core")
    _put(bundle, "_internal/scipy.libs/libgfortran-040039e1.so.5.0.0", b"gfortran")
    _put(bundle, "_internal/PySide6/QtCore.abi3.so", b"abi3")
    _put(bundle, "_internal/notes/foo.so.txt", b"text, not a library")
    _put(bundle, "_internal/notes/foo.so.6a", b"not a version")
    dists = [
        tool.DistFiles(
            "PySide6_Essentials",
            "6.12",
            {"pyside6/qt/lib/libqt6core.so.6": h_core, "pyside6/readme.so.txt": None},
        )
    ]
    found = {b.path: b for b in tool.build_inventory(bundle, dists)}
    assert set(found) == {
        "_internal/PySide6/Qt/lib/libQt6Core.so.6",
        "_internal/scipy.libs/libgfortran-040039e1.so.5.0.0",
        "_internal/PySide6/QtCore.abi3.so",
    }
    core = found["_internal/PySide6/Qt/lib/libQt6Core.so.6"]
    assert (core.owner, core.match) == ("PySide6_Essentials 6.12", "path")


@pytest.mark.parametrize(
    ("rel", "listed"),
    [
        ("a/libQt6Core.so.6", True),
        ("a/libfoo.so.5.0.0", True),
        ("a/ext.so", True),
        ("a/x.dll", True),
        ("a/x.pyd", True),
        ("a/x.dylib", True),
        ("a/foo.so.txt", False),
        ("a/foo.so.", False),
        ("a/foo.so.6a", False),
        ("a/foo.so\n", False),
        ("a/foo.sox", False),
    ],
)
def test_is_listed_native_suffixes(tool: ModuleType, rel: str, listed: bool) -> None:
    assert tool.is_listed(rel) is listed


def test_name_fallback_when_unique(tool: ModuleType, tmp_path: Path) -> None:
    bundle = tmp_path / "b"
    _put(bundle, "_internal/flat.dll", b"x")
    dists = [tool.DistFiles("vtk", "9", {"vtk.libs/flat.dll": None})]
    (binary,) = tool.build_inventory(bundle, dists)
    assert (binary.owner, binary.match) == ("vtk 9", "name")


def test_reports_and_cli(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = tmp_path / "mrfoundry"
    _put(bundle, "_internal/python313.dll", b"cpython")
    _put(bundle, "_internal/pkg/ext.so", b"so")
    out = tmp_path / "out"
    assert tool.main([str(bundle), str(out)]) == 0
    data = json.loads((out / "native-binaries.json").read_text(encoding="utf-8"))
    assert data["total_files"] == 2
    assert data["total_bytes"] == len(b"cpython") + len(b"so")
    md = (out / "native-binaries.md").read_text(encoding="utf-8")
    assert "`_internal/python313.dll`" in md
    assert hashlib.sha256(b"cpython").hexdigest() in md
    assert "native files" in capsys.readouterr().out


def test_missing_bundle_is_an_error(tool: ModuleType, tmp_path: Path) -> None:
    assert tool.main([str(tmp_path / "nope"), str(tmp_path / "out")]) == 1


@pytest.mark.parametrize(
    "rel",
    [None, "readme.txt", "_internal/PySide6/translations/qt_pl.qm"],
    ids=["empty", "no-native-file", "only-a-qt-catalog"],
)
def test_a_bundle_without_a_native_file_is_an_error(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], rel: str | None
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    if rel is not None:
        _put(bundle, rel, b"not a native binary")
    out = tmp_path / "out"
    assert tool.main([str(bundle), str(out)]) == 1
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [f"error: {bundle} holds no native binary"]
    assert captured.out == ""
    assert not out.exists()


@pytest.mark.parametrize("below", [False, True], ids=["is-a-file", "below-a-file"])
def test_an_output_folder_that_cannot_be_created_is_refused_before_the_hashing(
    tool: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    below: bool,
) -> None:
    def no_hashing(path: Path) -> str:
        pytest.fail(f"{path} was hashed before the output folder was checked")

    monkeypatch.setattr(tool, "sha256_of", no_hashing)
    bundle = tmp_path / "bundle"
    _put(bundle, "_internal/python313.dll", b"cpython")
    file = tmp_path / "afile"
    file.write_bytes(b"keep me")
    out = file / "out" if below else file
    assert tool.main([str(bundle), str(out)]) == 1
    captured = capsys.readouterr()
    (line,) = captured.err.splitlines()
    assert line.startswith(f"error: {out}: ")
    assert captured.out == ""
    assert file.read_bytes() == b"keep me"


@pytest.mark.parametrize("name", ["native-binaries.json", "native-binaries.md"])
def test_a_report_that_cannot_be_written_is_an_error(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    bundle = tmp_path / "bundle"
    _put(bundle, "_internal/python313.dll", b"cpython")
    blocked = tmp_path / "out" / name
    blocked.mkdir(parents=True)  # a folder in the place of the report file
    assert tool.main([str(bundle), str(tmp_path / "out")]) == 1
    captured = capsys.readouterr()
    (line,) = captured.err.splitlines()
    assert line.startswith(f"error: {blocked}: ")
    assert captured.out == ""


def test_installed_distributions_lists_numpy(tool: ModuleType) -> None:
    names = {d.name.lower() for d in tool.installed_distributions()}
    assert "numpy" in names


def test_a_renamed_copy_of_an_installed_file_is_matched_by_its_record_hash(
    tool: ModuleType, tmp_path: Path
) -> None:
    """Uses the real RECORD files, whose hashes come as ``importlib.metadata.FileHash``."""
    # An extension module of numpy: other wheels can ship the same DLL as numpy.libs (msvcp140).
    listed = [f for f in files("numpy") or [] if tool.is_listed(f.as_posix())]
    source = next(f for f in listed if f.parts[0] == "numpy")
    data = Path(str(source.locate())).read_bytes()
    bundle = tmp_path / "mrfoundry"
    digest = _put(bundle, "_internal/renamed_by_the_test.dll", data)
    dists = tool.installed_distributions()
    (numpy,) = [d for d in dists if d.name.lower() == "numpy"]
    assert numpy.files[source.as_posix().lower()] == digest
    (binary,) = tool.build_inventory(bundle, dists)
    assert (binary.owner, binary.match) == (numpy.label, "hash")


def test_our_own_extension_module_is_marked_as_own(tool: ModuleType, tmp_path: Path) -> None:
    bundle = tmp_path / "mrfoundry"
    rel = "mrfoundry/native/_native.cp313-win_amd64.pyd"
    digest = _put(bundle, f"_internal/{rel}", b"native")
    _put(bundle, "_internal/numpy/x.pyd", b"numpy")
    dists = [
        tool.DistFiles("mrf-native", "0.0.0", {rel: digest}),
        tool.DistFiles("numpy", "2", {"numpy/x.pyd": None}),
    ]
    binaries = tool.build_inventory(bundle, dists)
    groups = {g["owner"]: g for g in json.loads(tool.render_json(binaries))["groups"]}
    assert groups["mrf-native 0.0.0"]["own"] is True
    (entry,) = groups["mrf-native 0.0.0"]["files"]
    assert (entry["path"], entry["sha256"], entry["match"]) == (f"_internal/{rel}", digest, "path")
    assert groups["numpy 2"]["own"] is False
    markdown = tool.render_markdown(binaries)
    assert "| mrf-native 0.0.0 (own) | 1 | 6 |" in markdown
    assert "## mrf-native 0.0.0 (own)" in markdown
    assert "numpy 2 (own)" not in markdown


@pytest.mark.parametrize(
    ("owner", "own"),
    [("mrf_native 0.0.0", True), ("mrfx 1", False), ("(none)", False), ("(ambiguous)", False)],
)
def test_is_own(tool: ModuleType, owner: str, own: bool) -> None:
    assert tool.is_own(owner) is own


def test_the_installed_mrf_native_lists_its_compiled_module(tool: ModuleType) -> None:
    """The RECORD of the editable install names the file, so the bundle's copy gets its owner."""
    (dist,) = [d for d in tool.installed_distributions() if d.name == "mrf-native"]
    assert [f for f in dist.files if f.startswith("mrfoundry/native/_native.")]
