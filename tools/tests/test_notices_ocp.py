"""Tests for ``tools/notices_ocp.py`` (notices of the libraries in cadquery_ocp_novtk.libs)."""

import hashlib
import importlib.util
import re
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ocp() -> ModuleType:
    return _load("notices_ocp")


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load("third_party_licenses")


def test_every_license_file_is_the_upstream_bytes(ocp: ModuleType) -> None:
    files = [f for c in ocp.COMPONENTS for f in c.files]
    assert len(files) == 34
    for f in files:
        content = f.content
        assert hashlib.sha256(content).hexdigest() == f.sha256, f.url
        if f.git_blob is not None:
            assert ocp.git_blob_sha(content) == f.git_blob, f.url
        else:
            assert f.url.startswith(
                "https://svn.code.sf.net/p/freeimage/svn/FreeImage/tags/3.18.0/"
            )
        assert f.url.endswith(f.name)


def test_every_dll_of_the_folder_is_covered_exactly_once(ocp: ModuleType) -> None:
    assert len(ocp.LIBS_DLLS) == len(set(ocp.LIBS_DLLS)) == 71
    covered = [dll for c in ocp.COMPONENTS for dll in c.dlls] + list(ocp.COVERED_ELSEWHERE)
    assert sorted(covered) == sorted(ocp.LIBS_DLLS)
    assert len([dll for dll in ocp.LIBS_DLLS if dll.startswith("TK")]) == 47


def test_installed_wheel_folder_matches_the_table(ocp: ModuleType) -> None:
    """On Windows the installed wheel's .libs folder must hold exactly the listed DLLs."""
    if sys.platform != "win32":
        pytest.skip("the table describes the Windows wheel")
    try:
        dist = distribution(ocp.WHEEL)
    except PackageNotFoundError:
        pytest.skip(f"{ocp.WHEEL} is not installed")
    libs = Path(str(dist.locate_file(ocp.LIBS_DIRNAME)))
    if not libs.is_dir():
        pytest.skip(f"no {ocp.LIBS_DIRNAME} folder")
    if dist.version != ocp.WHEEL_VERSION:
        pytest.skip(f"{ocp.WHEEL} {dist.version} installed, table is for {ocp.WHEEL_VERSION}")
    names = sorted(re.sub(r"-[0-9a-f]{32}\.dll$", "", p.name) for p in libs.glob("*.dll"))
    assert names == sorted(ocp.LIBS_DLLS)


def test_notices_carry_versions_texts_and_notes(ocp: ModuleType, tool: ModuleType) -> None:
    notices = ocp.ocp_notices(tool, installed=ocp.WHEEL_VERSION)
    assert len(notices) == len(ocp.COMPONENTS) == 21
    by_name = {n.name: n for n in notices}
    assert len(by_name) == len(notices)
    occt = by_name["Open CASCADE Technology (in cadquery-ocp-novtk)"]
    assert occt.version == "8.0.1"
    assert occt.declared == "LGPL-2.1-only WITH OCCT-exception-1.0"
    assert [lf.relative_path for lf in occt.license_files] == [
        "LICENSE_LGPL_21.txt",
        "OCCT_LGPL_EXCEPTION.txt",
    ]
    assert "Open CASCADE exception (version 1.0)" in occt.license_files[1].text
    assert "TKernel-<hash>.dll" in occt.license_note
    for n in notices:
        assert n.license_files
        assert n.license_note is not None
        assert "does not decide" in n.license_note
        # Names and versions become folder names in packages/ on Windows.
        assert not re.search(r'[<>:"/\\|?*]', n.directory), n.directory
    assert by_name["Little CMS (in cadquery-ocp-novtk)"].version == "2.19.1"
    assert "2.19.0.0" in by_name["Little CMS (in cadquery-ocp-novtk)"].license_note
    assert "TODO(source)" in by_name["FreeImage (in cadquery-ocp-novtk)"].license_note
    assert "TODO(source)" in by_name["LibRaw (in cadquery-ocp-novtk)"].license_note


def test_version_label_flags_another_wheel_version(ocp: ModuleType, tool: ModuleType) -> None:
    other = ocp.ocp_notices(tool, installed="9.0.0.0.0")
    assert all("TODO(source)" in n.version and "9.0.0.0.0" in n.version for n in other)
    missing = ocp.ocp_notices(tool, installed="")
    assert all("installed none" in n.version for n in missing)


def test_freeimage_gplv3_keeps_its_windows_1252_bytes(ocp: ModuleType) -> None:
    gplv3 = next(f for c in ocp.COMPONENTS for f in c.files if f.name == "license-gplv3.txt")
    assert gplv3.encoding == "cp1252"
    assert gplv3.crlf
    assert b"\x93This License\x94" in gplv3.content


def test_runtime_notices_include_the_ocp_libraries_only_on_windows(
    ocp: ModuleType, tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    expected = [f"{c.name} (in {ocp.WHEEL})" for c in ocp.COMPONENTS]
    assert [n.name for n in on_windows if n.name in expected] == expected
    assert not [n for n in elsewhere if n.name in expected]
    text = tool.render_notices(on_windows)
    assert "Open CASCADE Technology (in cadquery-ocp-novtk) " in text
    assert "--- OCCT_LGPL_EXCEPTION.txt ---" in text


def test_written_output_holds_exact_copies(
    ocp: ModuleType, tool: ModuleType, tmp_path: Path
) -> None:
    notices = ocp.ocp_notices(tool, installed=ocp.WHEEL_VERSION)
    tool.write_output(notices, tmp_path / "out")
    assert tool.check_output(notices, tmp_path / "out") == []
    for component, notice in zip(ocp.COMPONENTS, notices, strict=True):
        for f in component.files:
            copy = tmp_path / "out" / tool.PACKAGES_DIRNAME / notice.directory / f.name
            assert hashlib.sha256(copy.read_bytes()).hexdigest() == f.sha256


def test_binding_license_files_are_the_upstream_bytes(ocp: ModuleType) -> None:
    assert [p.distribution for p in ocp.BINDING_PACKAGES] == [ocp.WHEEL, "cadquery-ocp-proxy"]
    blobs = {}
    for package in ocp.BINDING_PACKAGES:
        assert package.version == ocp.WHEEL_VERSION
        for f in package.files:
            content = f.content
            assert hashlib.sha256(content).hexdigest() == f.sha256, f.url
            assert ocp.git_blob_sha(content) == f.git_blob, f.url
            assert f.url.endswith("/" + f.name)
            assert content.startswith(b" " * 33 + b"Apache License\n")
            blobs[f.url] = f.git_blob
    assert blobs == {
        "https://github.com/CadQuery/OCP/blob/8.0.1.1/LICENSE": (
            "973d76657112f210a900b1e6986cff0963747753"
        ),
        "https://github.com/CadQuery/ocp-build-system/blob/v8.0.1.1.0/LICENSE": (
            "261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64"
        ),
    }
    ocp_license, build_system_license = (p.files[0] for p in ocp.BINDING_PACKAGES)
    assert b"Copyright 2020 OCP contributors" in ocp_license.content
    assert b"Copyright [yyyy] [name of copyright owner]" in build_system_license.content
    assert "TODO(source)" in ocp.BINDING_PACKAGES[0].note
    assert "pybind11" in ocp.BINDING_PACKAGES[0].note


def test_binding_package_matches_only_the_checked_version(ocp: ModuleType) -> None:
    assert ocp.binding_package("cadquery-ocp-novtk", "8.0.1.1.0") is ocp.BINDING_PACKAGES[0]
    assert ocp.binding_package("cadquery_ocp_novtk", "8.0.1.1.0") is ocp.BINDING_PACKAGES[0]
    assert ocp.binding_package("CadQuery-OCP-Proxy", "8.0.1.1.0") is ocp.BINDING_PACKAGES[1]
    assert ocp.binding_package("cadquery-ocp-novtk", "8.0.1.2.0") is None
    assert ocp.binding_package("cadquery-ocp", "8.0.1.1.0") is None


@pytest.mark.parametrize("name", ["cadquery-ocp-novtk", "cadquery-ocp-proxy"])
def test_installed_binding_wheel_gets_the_upstream_license(
    ocp: ModuleType, tool: ModuleType, name: str
) -> None:
    try:
        dist = distribution(name)
    except PackageNotFoundError:
        pytest.skip(f"{name} is not installed")
    package = ocp.binding_package(name, dist.version)
    if package is None:
        pytest.skip(f"{name} {dist.version} installed, the table is for {ocp.WHEEL_VERSION}")
    notice = tool.collect_notice(dist)
    assert notice.declared.startswith("Apache-2.0")
    assert [(lf.relative_path, lf.content) for lf in notice.license_files] == [
        (f.name, f.content) for f in package.files
    ]
    assert notice.license_note == package.note
    assert "ships no license file" in tool.render_notices([notice])


def test_pybind11_is_compiled_into_the_module_with_its_upstream_license(
    ocp: ModuleType, tool: ModuleType
) -> None:
    pybind11 = next(c for c in ocp.COMPONENTS if c.name == "pybind11")
    assert pybind11.version == "2.13.6"
    assert pybind11.dlls == ()
    assert pybind11.compiled_into == "OCP/OCP.cp313-win_amd64.pyd"
    assert pybind11.license_expression == "BSD-3-Clause"
    (license_file,) = pybind11.files
    assert license_file.url == "https://github.com/pybind/pybind11/blob/v2.13.6/LICENSE"
    assert license_file.git_blob == "e466b0dfda14f3a7c8ece512937eb99c8b7b6d68"
    assert license_file.content.startswith(b"Copyright (c) 2016 Wenzel Jakob")
    assert b"3. Neither the name of the copyright holder" in license_file.content
    # The evidence for the version: the strings in the module and the recipe's pin.
    assert "__pybind11_internals_v5_msvc_mscver1951__" in pybind11.version_source
    assert "_pybind11_conduit_v1_" in pybind11.version_source
    assert "v2.12.1" in pybind11.version_source
    notice = next(
        n
        for n in ocp.ocp_notices(tool, installed=ocp.WHEEL_VERSION)
        if n.name == f"pybind11 (in {ocp.WHEEL})"
    )
    assert notice.license_note.startswith("Compiled into OCP/OCP.cp313-win_amd64.pyd")
    assert "<hash>.dll" not in notice.license_note
    assert "TODO(source)" in notice.license_note  # other header code is still unreviewed


def test_rapidjson_is_compiled_into_the_occt_dlls_with_its_upstream_license(
    ocp: ModuleType, tool: ModuleType
) -> None:
    rapidjson = next(c for c in ocp.COMPONENTS if c.name == "RapidJSON")
    assert rapidjson.version == "1.1.0.post20250205"
    assert rapidjson.dlls == ()
    assert "TKDEGLTF" in (rapidjson.compiled_into or "")
    assert rapidjson.license_expression == "MIT"
    (license_file,) = rapidjson.files
    assert license_file.url == (
        "https://github.com/Tencent/rapidjson/blob/24b5e7a8b27f42fa16b96fc70aade9106cf7102f/"
        "license.txt"
    )
    assert license_file.git_blob == "7ccc161c84b243687498a0dae5043c1da6173ac4"
    assert license_file.content.startswith(b"Tencent is pleased to support")
    assert "24b5e7a8b27f42fa16b96fc70aade9106cf7102f" in rapidjson.version_source
    notice = next(
        n
        for n in ocp.ocp_notices(tool, installed=ocp.WHEEL_VERSION)
        if n.name == f"RapidJSON (in {ocp.WHEEL})"
    )
    assert notice.license_note.startswith("Compiled into cadquery_ocp_novtk.libs/TKDEGLTF-<hash>")


def test_installed_tkdegltf_has_the_rapidjson_strings(ocp: ModuleType) -> None:
    if sys.platform != "win32":
        pytest.skip("the table describes the Windows wheel")
    try:
        dist = distribution(ocp.WHEEL)
    except PackageNotFoundError:
        pytest.skip(f"{ocp.WHEEL} is not installed")
    libs = Path(str(dist.locate_file(ocp.LIBS_DIRNAME)))
    dlls = list(libs.glob("TKDEGLTF-*.dll"))
    if dist.version != ocp.WHEEL_VERSION or len(dlls) != 1:
        pytest.skip("not the wheel the table was checked for")
    assert b"rapidjson" in dlls[0].read_bytes().lower()


def test_lcms2_resource_version_gap_is_explained_by_the_recipe(ocp: ModuleType) -> None:
    lcms2 = next(c for c in ocp.COMPONENTS if c.name == "Little CMS")
    assert "TODO(source)" not in lcms2.version_source
    assert "Projects/VC2022/lcms2.rc" in lcms2.version_source
    assert "2,19,0,0" in lcms2.version_source


def test_jxrlib_is_recorded_as_static_with_the_license_text_still_open(ocp: ModuleType) -> None:
    freeimage = next(c for c in ocp.COMPONENTS if c.name == "FreeImage")
    assert "statically" in (freeimage.remark or "")
    assert "TODO(source)" in (freeimage.remark or "")
    assert all("jxr" not in f.name.lower() for f in freeimage.files)


def test_installed_module_has_the_pybind11_strings(ocp: ModuleType) -> None:
    """The installed OCP module carries the pybind11 internals ID the version rests on."""
    try:
        dist = distribution(ocp.WHEEL)
    except PackageNotFoundError:
        pytest.skip(f"{ocp.WHEEL} is not installed")
    if dist.version != ocp.WHEEL_VERSION:
        pytest.skip(f"{ocp.WHEEL} {dist.version} installed, table is for {ocp.WHEEL_VERSION}")
    pybind11 = next(c for c in ocp.COMPONENTS if c.name == "pybind11")
    module = Path(str(dist.locate_file(pybind11.compiled_into)))
    if not module.is_file():
        pytest.skip(f"no {pybind11.compiled_into} (not the Windows wheel)")
    data = module.read_bytes()
    assert b"__pybind11_internals_v5_msvc_mscver1951__" in data
    assert b"_pybind11_conduit_v1_" in data
    assert hashlib.sha256(data).hexdigest() in pybind11.version_source


@pytest.mark.parametrize(
    ("name", "upstream", "conda"),
    [
        ("LibRaw", "LGPL-2.1-only OR CDDL-1.0", '"LGPL-2.1-only"'),
        ("FreeType", "FTL OR GPL-2.0-or-later", '"GPL-2.0-only OR FTL"'),
        ("Zstandard", "BSD-3-Clause OR GPL-2.0-only", '"BSD-3-Clause"'),
    ],
)
def test_upstream_license_is_the_label_and_conda_field_a_note(
    ocp: ModuleType, tool: ModuleType, name: str, upstream: str, conda: str
) -> None:
    component = next(c for c in ocp.COMPONENTS if c.name == name)
    assert component.license_expression == upstream
    assert component.conda_license.startswith(conda + " (the license field of conda-forge")
    assert "upstream" in component.license_source
    assert "conda-forge" not in component.license_source
    notice = next(
        n
        for n in ocp.ocp_notices(tool, installed=ocp.WHEEL_VERSION)
        if n.name == f"{name} (in {ocp.WHEEL})"
    )
    assert notice.declared == upstream
    assert f"The conda-forge package declares {conda} (the license field" in notice.license_note


def test_conda_field_note_only_where_it_differs(ocp: ModuleType) -> None:
    with_note = [c.name for c in ocp.COMPONENTS if c.conda_license]
    assert with_note == ["LibRaw", "FreeType", "Zstandard"]
    for c in ocp.COMPONENTS:
        if c.conda_license:
            assert f'"{c.license_expression}"' not in c.conda_license


def _installed_wheel(ocp: ModuleType) -> Any:
    try:
        dist = distribution(ocp.WHEEL)
    except PackageNotFoundError:
        pytest.skip(f"{ocp.WHEEL} is not installed")
    if dist.version != ocp.WHEEL_VERSION:
        pytest.skip(f"{ocp.WHEEL} {dist.version} installed, table is for {ocp.WHEEL_VERSION}")
    return dist


def _installed_module(ocp: ModuleType) -> bytes:
    path = Path(str(_installed_wheel(ocp).locate_file("OCP/OCP.cp313-win_amd64.pyd")))
    if not path.is_file():
        pytest.skip("no OCP module (not the Windows wheel)")
    return path.read_bytes()


def test_fmt_is_compiled_into_the_module_with_its_upstream_license(
    ocp: ModuleType, tool: ModuleType
) -> None:
    fmt = next(c for c in ocp.COMPONENTS if c.name == "fmt")
    assert fmt.version == "12.2.0"
    assert fmt.dlls == ()
    assert fmt.compiled_into == "OCP/OCP.cp313-win_amd64.pyd"
    assert fmt.license_expression == "MIT"
    (license_file,) = fmt.files
    assert license_file.url == "https://github.com/fmtlib/fmt/blob/12.2.0/LICENSE"
    assert license_file.git_blob == "795fdaec8f2ce6fcc97bbb15d1a6ac073af7bd17"
    assert license_file.content.startswith(b"Copyright (c) 2012 - present, Victor Zverovich")
    notice = next(
        n
        for n in ocp.ocp_notices(tool, installed=ocp.WHEEL_VERSION)
        if n.name == f"fmt (in {ocp.WHEEL})"
    )
    assert notice.license_note.startswith("Compiled into OCP/OCP.cp313-win_amd64.pyd")


def test_installed_module_has_the_fmt_type_names(ocp: ModuleType) -> None:
    """The installed OCP module carries the fmt v12 type names the entry rests on."""
    data = _installed_module(ocp)
    fmt = next(c for c in ocp.COMPONENTS if c.name == "fmt")
    assert b".?AVformat_error@v12@fmt@@" in data
    assert b"format_facet@Vlocale@std@@@v12@fmt@@" in data
    assert hashlib.sha256(data).hexdigest() in fmt.version_source


def test_installed_module_has_no_draco_namespace_or_flex_strings(ocp: ModuleType) -> None:
    data = _installed_module(ocp).lower()
    assert b"draco::" not in data
    assert b"flex scanner" not in data
    assert b"rapidjson" in data  # the other header-only library the module shows


def test_installed_parser_dlls_have_the_flex_and_bison_strings(ocp: ModuleType) -> None:
    """TKExpress and TKDESTEP carry the generated-parser strings the open notices rest on."""
    if sys.platform != "win32":
        pytest.skip("the table describes the Windows wheel")
    libs = Path(str(_installed_wheel(ocp).locate_file(ocp.LIBS_DIRNAME)))
    expected = {
        "TKExpress": (b"memory exhausted", b"fatal flex scanner internal error--end of buffer"),
        "TKDESTEP": (b"syntax error, unexpected %s", b"fatal flex scanner internal error--no act"),
    }
    for name, strings in expected.items():
        dlls = list(libs.glob(f"{name}-*.dll"))
        if len(dlls) != 1:
            pytest.skip(f"no single {name} DLL")
        data = dlls[0].read_bytes()
        for text in strings:
            assert text in data, (name, text)
    open_items = " ".join(ocp.UNCONFIRMED)
    assert "Bison 3.7.4" in open_items
    assert "417ef432378ea937741163be101ee3611c3a7c5a" in open_items
    assert "TODO(source)" in open_items
