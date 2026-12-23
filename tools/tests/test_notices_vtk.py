"""Tests for ``tools/notices_vtk.py`` and its use in ``tools/third_party_licenses.py``."""

import hashlib
import importlib.util
import re
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "third_party_licenses.py"
_FORBIDDEN_IN_DIRECTORY = re.compile(r'[\\/:*?"<>|]')


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("third_party_licenses", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


@pytest.fixture(scope="module")
def vtk(tool: ModuleType) -> ModuleType:
    module: ModuleType = tool._sibling_module("notices_vtk")
    return module


def _blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def test_texts_are_the_files_of_the_vtk_tag(vtk: ModuleType) -> None:
    used = [path for lib in vtk.LIBRARIES for path in lib.text_paths]
    assert len(used) == len(set(used))
    assert set(used) == set(vtk.TEXTS) == set(vtk.TEXT_BLOB_SHA1)
    for path, text in vtk.TEXTS.items():
        assert _blob_sha1(text.encode("utf-8")) == vtk.TEXT_BLOB_SHA1[path], path
        assert text.strip(), path


def test_upstream_texts_are_the_files_fetched_at_the_update_sh_tag(vtk: ModuleType) -> None:
    used = [key for lib in vtk.LIBRARIES for key in lib.upstream_texts]
    assert len(used) == len(set(used)) == 3
    assert set(used) == set(vtk.UPSTREAM_SOURCES) == set(vtk.UPSTREAM_TEXTS)
    assert set(used) == set(vtk.UPSTREAM_BLOB_SHA1)
    for key, text in vtk.UPSTREAM_TEXTS.items():
        assert _blob_sha1(text.encode("utf-8")) == vtk.UPSTREAM_BLOB_SHA1[key], key
        source = vtk.UPSTREAM_SOURCES[key]
        assert key == f"{source.repository.split('/')[-1].removesuffix('.git')}/{source.path}"
        assert source.repository.startswith("https://gitlab.kitware.com/third-party/")
        assert source.ref.startswith("for/vtk-")
        assert re.fullmatch(r"[0-9a-f]{40}", source.commit), key
        assert source.url.endswith(f"/-/blob/{source.ref}/{source.path}")
    by_name = {lib.name: lib for lib in vtk.LIBRARIES}
    for name, key in [
        ("FreeType (vendored by VTK)", "freetype/docs/GPLv2.TXT"),
        ("KISS FFT (vendored by VTK)", "kissfft/LICENSES/BSD-3-Clause"),
        ("XZ Utils liblzma (vendored by VTK)", "xz/COPYING.0BSD"),
    ]:
        lib = by_name[name]
        assert lib.upstream_texts == (key,)
        assert lib.todo is None  # the missing companion text was the only open point
        # The tag is the one update.sh pins, quoted in the version source.
        assert vtk.UPSTREAM_SOURCES[key].ref in lib.version_source
    assert "GNU GENERAL PUBLIC LICENSE" in vtk.UPSTREAM_TEXTS["freetype/docs/GPLv2.TXT"]
    assert "\x0c" in vtk.UPSTREAM_TEXTS["freetype/docs/GPLv2.TXT"]  # form feeds kept


def test_header_only_entries_name_modules_and_evidence(vtk: ModuleType) -> None:
    header_only = [lib for lib in vtk.LIBRARIES if not lib.dlls]
    assert len(header_only) == 8
    for lib in header_only:
        assert "header-only" in lib.name
        assert lib.compiled_into, lib.name
        assert lib.evidence, lib.name
        assert lib.text_paths, lib.name
        if lib.name in vtk.BINARY_MARKERS:
            dll, marker = vtk.BINARY_MARKERS[lib.name]
            assert dll in lib.compiled_into, lib.name
            assert marker in lib.evidence, lib.name
        else:
            assert lib.evidence.startswith("source only"), lib.name
            assert "inferred" in (lib.todo or "") or "macros" in lib.evidence, lib.name
    for lib in vtk.LIBRARIES:
        if lib.dlls:
            assert not lib.compiled_into, lib.name
            assert not lib.evidence, lib.name
    # Every ThirdParty folder of the VTK tag has an entry or a reason for having none.
    folders = {f"ThirdParty/{name}" for name in vtk.THIRD_PARTY_FOLDERS}
    covered = {lib.folder for lib in vtk.LIBRARIES}
    assert folders - covered == {f for f in vtk.NOT_BUNDLED if f.startswith("ThirdParty/")}
    assert not covered & set(vtk.NOT_BUNDLED)


def test_branch_pins_record_the_imported_upstream_commit(vtk: ModuleType) -> None:
    by_name = {lib.name: lib for lib in vtk.LIBRARIES}
    for name in [
        "KWSys (vendored by VTK)",
        "MetaIO (vendored by VTK)",
        "token (vendored by VTK)",
        "KWIML (header-only code vendored by VTK)",
    ]:
        lib = by_name[name]
        short = re.fullmatch(r"\d{4}-\d{2}-\d{2} \(([0-9a-f]{8})\)", lib.version)
        assert short, name
        upstream = re.search(r"imported upstream commit ([0-9a-f]{40})", lib.version_source)
        assert upstream, name
        assert upstream.group(1).startswith(short.group(1)), name
        assert "same git tree" in lib.version_source
        assert lib.todo is None
    for name in ["DICOMParser (vendored by VTK)", "VPIC reader (vendored by VTK)"]:
        assert "TODO(source)" in by_name[name].version
    vpic = by_name["VPIC reader (vendored by VTK)"]
    assert 'declares VERSION "unknown"' in vpic.version_source
    assert "https://github.com/lanl/vpic" in (vpic.todo or "")
    # VTK's own number for xdmf2 is also its number for xdmf3, so it is not used as the version.
    xdmf2 = by_name["XDMF2 (vendored by VTK)"]
    assert "TODO(source)" in xdmf2.version
    assert 'VERSION "1.2.11"' in (xdmf2.todo or "")
    assert 'XDMF_VERSION_STRING "2.1"' in (xdmf2.todo or "")
    assert "24470abd4314e60d2b8838447c75c7f7ea4d4132" in xdmf2.version_source


def test_every_library_has_texts_or_says_what_is_missing(vtk: ModuleType) -> None:
    names = [lib.name for lib in vtk.LIBRARIES]
    assert len(names) == len(set(names))
    for lib in vtk.LIBRARIES:
        assert lib.dlls or lib.compiled_into, lib.name
        assert lib.version_source, lib.name
        assert lib.text_paths or lib.todo, lib.name
        if "TODO(source)" in lib.version:
            assert lib.todo, lib.name
        for path in lib.text_paths:
            assert path.startswith(f"{lib.folder}/"), path
        if lib.folder:
            assert lib.home_page == f"{vtk.VTK_TREE_URL}/{lib.folder}"
            assert not lib.openxr_texts
            assert not lib.upstream_home
        else:
            # Not vendored by VTK: the texts come from the project's own repository.
            assert lib.home_page == lib.upstream_home != ""
            assert lib.openxr_texts
            assert not lib.text_paths
            assert not lib.upstream_texts


def test_openxr_texts_are_the_files_of_the_release_tag(vtk: ModuleType) -> None:
    (openxr,) = [lib for lib in vtk.LIBRARIES if lib.openxr_texts]
    assert openxr.name == "OpenXR Loader (in vtk.libs)"
    assert openxr.dlls == ("openxr_loader",)
    assert openxr.version == vtk.OPENXR_VERSION == "1.1.45"
    assert "download_openxr.cmake" in openxr.version_source
    assert "FileVersion 1.1.45.0" in openxr.version_source
    assert openxr.home_page.endswith(f"/KhronosGroup/OpenXR-SDK/tree/release-{openxr.version}")
    # Only the link from VTK's mirrored zip to the Khronos release asset stays open.
    assert openxr.todo is not None
    assert "not been compared byte for byte" in openxr.todo
    assert "TODO(source)" not in openxr.license_name
    keys = [f"OpenXR-SDK/{path}" for path in vtk.OPENXR_LICENSE_PATHS]
    assert list(openxr.openxr_texts) == keys
    assert set(keys) == set(vtk.OPENXR_SOURCES) == set(vtk.OPENXR_TEXTS)
    assert set(keys) == set(vtk.OPENXR_BLOB_SHA1)
    for key, text in vtk.OPENXR_TEXTS.items():
        assert _blob_sha1(text.encode("utf-8")) == vtk.OPENXR_BLOB_SHA1[key], key
        source = vtk.OPENXR_SOURCES[key]
        assert key == f"OpenXR-SDK/{source.path}"
        assert source.ref == f"release-{vtk.OPENXR_VERSION}"
        assert re.fullmatch(r"[0-9a-f]{40}", source.commit), key
        assert source.url == (
            f"https://github.com/KhronosGroup/OpenXR-SDK/blob/{source.ref}/{source.path}"
        )
    assert "Apache License" in vtk.OPENXR_TEXTS["OpenXR-SDK/LICENSE"]
    assert "Apache-2.0 OR MIT" in vtk.OPENXR_TEXTS["OpenXR-SDK/COPYING.adoc"]
    # The jsoncpp license OpenXR vendors is the very file VTK vendors for its own jsoncpp.
    jsoncpp = vtk.OPENXR_BLOB_SHA1["OpenXR-SDK/src/external/jsoncpp/LICENSE"]
    assert jsoncpp == vtk.TEXT_BLOB_SHA1["ThirdParty/jsoncpp/vtkjsoncpp/LICENSE"]


def test_versions_quote_the_update_sh_tag(vtk: ModuleType) -> None:
    by_name = {lib.name: lib for lib in vtk.LIBRARIES}
    hdf5 = by_name["HDF5 (vendored by VTK)"]
    assert (hdf5.version, hdf5.dlls) == ("1.14.6", ("vtkhdf5", "vtkhdf5_hl"))
    assert "for/vtk-20260130-1.14.6" in hdf5.version_source
    assert "ThirdParty/hdf5/update.sh" in hdf5.version_source
    for lib in vtk.LIBRARIES:
        tag = re.search(r"tag (\S+) in ThirdParty/", lib.version_source)
        if tag:
            assert tag.group(1).startswith(("for/vtk-", "exodus/for/vtk-", "ioss/for/vtk-"))
            assert lib.version.split(" ")[0] in tag.group(1), lib.name


def _vtk_libs() -> Path | None:
    try:
        folder = Path(str(distribution("vtk").locate_file("vtk.libs")))
    except PackageNotFoundError:
        return None
    # Only the Windows wheel has DLLs there; other platforms have no vtk.libs or .so files.
    return folder if folder.is_dir() and any(folder.glob("*.dll")) else None


@pytest.mark.skipif(_vtk_libs() is None, reason="the installed vtk wheel has no vtk.libs")
def test_every_third_party_dll_in_vtk_libs_has_an_entry(vtk: ModuleType) -> None:
    folder = _vtk_libs()
    assert folder is not None
    stems = {p.name.split("-")[0].removesuffix(".dll") for p in folder.glob("*.dll")}
    covered = {dll for lib in vtk.LIBRARIES for dll in lib.dlls}
    assert covered <= stems  # no entry for a DLL the wheel does not have
    # VTK's own modules (vtkCommonCore, ...) are covered by the wheel's Kitware license.
    own_modules = {s for s in stems if re.match(r"vtk[A-Z]", s)} - covered
    elsewhere = {s for s in stems if s.startswith(tuple(vtk.NOT_COVERED_HERE))}
    assert stems - covered - own_modules - elsewhere == set()
    # Header-only code is compiled into DLLs the wheel has.
    assert {dll for lib in vtk.LIBRARIES for dll in lib.compiled_into} <= stems


@pytest.mark.skipif(_vtk_libs() is None, reason="the installed vtk wheel has no vtk.libs")
def test_header_only_binary_markers_are_in_the_dlls(vtk: ModuleType) -> None:
    folder = _vtk_libs()
    assert folder is not None
    for name, (dll, marker) in vtk.BINARY_MARKERS.items():
        path = folder / f"{dll}-{vtk.VTK_VERSION}.dll"
        assert marker.encode("ascii") in path.read_bytes(), name


@pytest.mark.skipif(_vtk_libs() is None, reason="the installed vtk wheel has no vtk.libs")
def test_openxr_loader_dll_is_the_release_named_in_the_entry(vtk: ModuleType) -> None:
    folder = _vtk_libs()
    assert folder is not None
    (dll,) = folder.glob("openxr_loader-*.dll")
    data = dll.read_bytes()
    assert f"{vtk.OPENXR_VERSION}.0".encode("utf-16-le") in data  # FileVersion
    assert "OpenXR Loader".encode("utf-16-le") in data  # ProductName
    assert b"in Json::Value::" in data  # the jsoncpp copy is compiled in
    assert dll.name in "".join(lib.version_source for lib in vtk.LIBRARIES)


def test_vtk_notices_render_with_their_texts(tool: ModuleType, vtk: ModuleType) -> None:
    found = tool.vtk_notices(vtk.VTK_VERSION)
    assert [n.name for n in found] == [lib.name for lib in vtk.LIBRARIES]
    directories = [n.directory for n in found]
    assert len(directories) == len(set(directories))
    assert not [d for d in directories if _FORBIDDEN_IN_DIRECTORY.search(d)]
    text = tool.render_notices(found)
    for notice, lib in zip(found, vtk.LIBRARIES, strict=True):
        assert notice.version == lib.version
        assert notice.declared == lib.license_name, lib.name  # short enough to be a name
        assert f"{notice.name} {notice.version}" in text
        assert ", ".join(lib.dlls or lib.compiled_into) in (notice.license_note or "")
        assert len(notice.license_files) == (
            len(lib.text_paths) + len(lib.upstream_texts) + len(lib.openxr_texts)
        )
        if not lib.dlls:
            assert "Header-only, no DLL of its own" in (notice.license_note or "")
        for key in lib.upstream_texts:
            assert vtk.UPSTREAM_SOURCES[key].url in (notice.license_note or "")
    assert "GNU LIBRARY GENERAL PUBLIC LICENSE" in text  # gl2ps COPYING.LGPL
    assert "Mozilla Public License Version 2.0" in text  # eigen COPYING.MPL2
    assert vtk.UPSTREAM_TEXTS["xz/COPYING.0BSD"] in text  # fetched upstream
    assert "Copyright Notice and License Terms for" in text  # hdf5 COPYING
    assert "May you do good and not evil." in text  # sqlite
    assert f"License files: {tool.NO_LICENSE_FILE_NOTE}" not in text
    openxr = found[-1]
    assert openxr.name == "OpenXR Loader (in vtk.libs)"
    assert [f.relative_path for f in openxr.license_files] == list(vtk.OPENXR_LICENSE_PATHS)
    assert "Apache-2.0 OR MIT" in openxr.declared  # shown as a name, not as a pasted text
    for key in vtk.LIBRARIES[-1].openxr_texts:
        assert vtk.OPENXR_SOURCES[key].url in (openxr.license_note or "")
    # The one open point (zip mirror vs. Khronos asset) is still flagged.
    assert "TODO(source): the loader is not built from source by VTK" in (openxr.license_note or "")
    assert vtk.OPENXR_TEXTS["OpenXR-SDK/LICENSES/MIT.txt"] in text


def test_vtk_notices_flag_an_installed_vtk_of_another_version(tool: ModuleType) -> None:
    found = tool.vtk_notices("9.9.9")
    for notice in found:
        assert (notice.license_note or "").startswith("TODO(source): the installed vtk is 9.9.9")
    same = tool.vtk_notices(tool._sibling_module("notices_vtk").VTK_VERSION)
    assert not [n for n in same if (n.license_note or "").startswith("TODO(source): the installed")]


def test_vtk_notices_names_do_not_collide_with_the_cpython_libraries(
    tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    directories = [n.directory for n in on_windows]
    assert len(directories) == len(set(directories))
    assert "zlib (vendored by VTK)" in [n.name for n in on_windows]
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    assert [n.name for n in elsewhere] == ["CPython"]
    out = tmp_path / "licenses"
    tool.write_output(on_windows, out)
    assert tool.check_output(on_windows, out) == []
    copy = out / tool.PACKAGES_DIRNAME
    folder = {n.name: copy / n.directory for n in on_windows}
    assert (folder["HDF5 (vendored by VTK)"] / "vtkhdf5" / "COPYING_LBNL_HDF5").is_file()
    assert (folder["KISS FFT (vendored by VTK)"] / "LICENSES" / "BSD-3-Clause").is_file()
    eigen = folder["Eigen (header-only code vendored by VTK)"]
    assert (eigen / "vtkeigen" / "COPYING.MPL2").is_file()
    # Every VTK entry keeps a readable folder name (no sanitizing hash).
    for lib in tool._sibling_module("notices_vtk").LIBRARIES:
        assert folder[lib.name].name == f"{lib.name}-{lib.version}", lib.name
    openxr = folder["OpenXR Loader (in vtk.libs)"]
    assert (openxr / "src" / "external" / "jsoncpp" / "LICENSE").is_file()


@pytest.mark.skipif(_vtk_libs() is None, reason="the installed vtk wheel has no vtk.libs")
def test_hdf5_mercury_is_not_compiled_into_the_bundled_dll(vtk: ModuleType) -> None:
    folder = _vtk_libs()
    assert folder is not None
    assert set(vtk.NOT_BUNDLED_PARTS) == {"ThirdParty/hdf5/vtkhdf5/src/H5FDsubfiling/mercury"}
    data = (folder / f"vtkhdf5-{vtk.VTK_VERSION}.dll").read_bytes()
    assert b"Subfiling VFD is not enabled" in data
    assert b"mercury" not in data.lower()
