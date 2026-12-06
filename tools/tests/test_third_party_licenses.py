"""Tests for ``tools/third_party_licenses.py``."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "third_party_licenses.py"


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
def notices(tool: ModuleType) -> dict[str, Any]:
    found, problems = tool.collect_notices()
    assert problems == []
    return {n.name.lower(): n for n in found}


def test_pyside6_declares_lgpl_and_license_files_are_not_empty(notices: dict[str, Any]) -> None:
    notice = notices["pyside6"]
    assert "LGPL" in notice.declared
    assert all(lf.text.strip() for lf in notice.license_files)


def test_edt_declares_lgpl(notices: dict[str, Any]) -> None:
    assert "LGPL" in notices["edt"].declared


def test_workspace_packages_are_not_listed(notices: dict[str, Any]) -> None:
    assert not [name for name in notices if name.startswith("mrf-")]
    assert "numpy" in notices
    assert "shiboken6" in notices


def test_rendered_notices_contain_every_package_and_the_missing_file_note(
    tool: ModuleType, notices: dict[str, Any]
) -> None:
    text = tool.render_notices(list(notices.values()))
    for notice in notices.values():
        assert f"{notice.name} {notice.version}" in text
    # edt ships no license file: the note must be there, nothing guessed.
    edt = notices["edt"]
    assert not edt.license_files
    assert tool.NO_LICENSE_FILE_NOTE in text


def test_write_and_check_output(tool: ModuleType, tmp_path: Path) -> None:
    found, _ = tool.collect_notices()
    out = tmp_path / "licenses"
    tool.write_output(found, out)
    assert (out / tool.NOTICES_NAME).stat().st_size > 0
    assert tool.check_output(found, out) == []
    victim = next(p for p in out.joinpath(tool.PACKAGES_DIRNAME).rglob("*") if p.is_file())
    victim.write_bytes(b"changed")
    assert tool.check_output(found, out)


def _make_dist(site: Path, name: str, metadata_lines: list[str], files: dict[str, str]) -> None:
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "\n".join(["Metadata-Version: 2.4", f"Name: {name}", "Version: 1.0", *metadata_lines])
        + "\n",
        encoding="utf-8",
    )
    for rel, content in files.items():
        target = info / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))


def test_collect_from_synthetic_distributions(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site,
        "root-pkg",
        [
            "Requires-Dist: with-file",
            "Requires-Dist: no-file",
            "Requires-Dist: skipped; python_version < '3'",
        ],
        {},
    )
    _make_dist(
        site,
        "with-file",
        [
            "License-Expression: MIT",
            "License-File: LICENSE",
            "Project-URL: Homepage, https://example.invalid/with-file",
        ],
        {"licenses/LICENSE": "MIT text\n"},
    )
    _make_dist(site, "no-file", ["License: BSD-3-Clause"], {})
    monkeypatch.syspath_prepend(str(site))
    found, problems = tool.collect_notices("root-pkg")
    assert problems == []
    by_name = {n.name: n for n in found}
    assert set(by_name) == {"root-pkg", "with-file", "no-file"}
    assert by_name["with-file"].license_files[0].text == "MIT text\n"
    assert by_name["with-file"].home_page == "https://example.invalid/with-file"
    assert by_name["no-file"].license_files == []
    text = tool.render_notices(found)
    assert "MIT text" in text
    assert tool.NO_LICENSE_FILE_NOTE in text


def test_missing_required_distribution_is_a_problem(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "lonely", ["Requires-Dist: not-installed-anywhere-xyz"], {})
    monkeypatch.syspath_prepend(str(site))
    _, problems = tool.collect_notices("lonely")
    assert any("not-installed-anywhere-xyz" in p for p in problems)


def test_write_output_replaces_its_own_output(tool: ModuleType, tmp_path: Path) -> None:
    out = tmp_path / "licenses"
    tool.write_output([], out)
    tool.write_output([], out)  # a second run over our own output is fine
    assert (out / tool.NOTICES_NAME).is_file()
    empty = tmp_path / "empty"
    empty.mkdir()
    tool.write_output([], empty)
    assert (empty / tool.NOTICES_NAME).is_file()


def test_write_output_refuses_a_folder_with_other_files(tool: ModuleType, tmp_path: Path) -> None:
    precious = tmp_path / "work"
    precious.mkdir()
    (precious / "thesis.docx").write_text("do not delete")
    with pytest.raises(ValueError, match="refusing to delete"):
        tool.write_output([], precious)
    assert (precious / "thesis.docx").read_text() == "do not delete"
    assert tool.main([str(precious)]) == 1
    assert (precious / "thesis.docx").exists()
    a_file = tmp_path / "file.txt"
    a_file.write_text("x")
    with pytest.raises(ValueError, match="not a directory"):
        tool.write_output([], a_file)


def test_licenseref_file_not_matching_the_declared_license_gets_a_note(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site,
        "qtlike",
        [
            "License-Expression: LGPL-3.0-only OR GPL-3.0-only",
            "License-File: LicenseRef-Qt-Commercial.txt",
        ],
        {"licenses/LicenseRef-Qt-Commercial.txt": "commercial text\n"},
    )
    _make_dist(
        site,
        "matching",
        ["License-Expression: LicenseRef-Mine", "License-File: LicenseRef-Mine.txt"],
        {"licenses/LicenseRef-Mine.txt": "mine\n"},
    )
    monkeypatch.syspath_prepend(str(site))
    qt, _ = tool.collect_notices("qtlike")
    note = qt[0].license_note
    assert note is not None
    assert "LicenseRef-Qt-Commercial.txt" in note
    assert "LGPL-3.0-only OR GPL-3.0-only" in note
    assert "NOTE: " + note in tool.render_notices(qt)
    matching, _ = tool.collect_notices("matching")
    assert matching[0].license_note is None


def test_real_qt_notices_carry_the_note_when_only_licenseref_is_shipped(
    notices: dict[str, Any],
) -> None:
    for name in ("pyside6", "shiboken6"):
        notice = notices[name]
        names = [Path(lf.relative_path).name for lf in notice.license_files]
        if names and all(n.startswith("LicenseRef-") for n in names):
            assert notice.license_note is not None


def test_check_compares_with_the_files_on_disk(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "disk-pkg", ["License-File: LICENSE"], {"licenses/LICENSE": "original"})
    monkeypatch.syspath_prepend(str(site))
    found, _ = tool.collect_notices("disk-pkg")
    out = tmp_path / "out"
    tool.write_output(found, out)
    assert tool.check_output(found, out) == []
    # The package's file changes after it was read: the written copy no longer matches it.
    (site / "disk_pkg-1.0.dist-info" / "licenses" / "LICENSE").write_bytes(b"changed")
    assert any("differs" in p for p in tool.check_output(found, out))


def test_cpython_notice_uses_the_license_file_of_the_interpreter(
    tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE.txt").write_text("PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2\n")
    notice, problems = tool.cpython_notice(str(tmp_path))
    assert problems == []
    assert notice is not None
    assert notice.name == "CPython"
    assert notice.license_expression == "PSF-2.0"
    assert notice.license_files[0].text.startswith("PYTHON SOFTWARE FOUNDATION LICENSE")
    missing, problems = tool.cpython_notice(str(tmp_path / "nowhere"))
    assert missing is None
    assert problems


def test_runtime_notices_add_msvc_only_on_windows(tool: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    assert [n.name for n in on_windows] == [
        "CPython",
        "Microsoft Visual C++ Runtime",
        "Microsoft Universal C Runtime",
        "OpenSSL",
        "libffi",
        "expat",
        "mpdecimal",
        "zlib",
        "xz (liblzma)",
    ]
    assert [n.name for n in elsewhere] == ["CPython"]
    msvc = on_windows[1]
    assert msvc.license_files == []
    assert msvc.license_note is not None
    assert "Software License Terms" in msvc.license_note
    text = tool.render_notices(on_windows)
    assert "NOTE: " + msvc.license_note in text
    assert "psf text" in text
    assert tool.NO_LICENSE_FILE_NOTE not in text.split("Microsoft Visual C++ Runtime 14")[-1]


def test_openssl_version_comes_from_the_interpreter_string(tool: ModuleType) -> None:
    assert tool.openssl_version("OpenSSL 3.5.9 29 Sep 2026") == "3.5.9"
    assert tool.openssl_version("OpenSSL 3.0.13 30 Jan 2024") == "3.0.13"
    assert tool.openssl_version("LibreSSL 3.8.2") == "3.x"  # not the Apache-2.0 OpenSSL text
    assert tool.openssl_version() != ""


def test_openssl_and_libffi_notices_carry_the_upstream_license_texts(tool: ModuleType) -> None:
    openssl = tool.openssl_notice("OpenSSL 3.5.9 29 Sep 2026")
    assert (openssl.name, openssl.version) == ("OpenSSL", "3.5.9")
    assert openssl.license_expression == "Apache-2.0"
    (text,) = [lf.text for lf in openssl.license_files]
    assert text.lstrip().startswith("Apache License")
    assert "Version 2.0, January 2004" in text
    assert "END OF TERMS AND CONDITIONS" in text
    libffi = tool.libffi_notice()
    assert libffi.name == "libffi"
    assert libffi.license_expression == "MIT"
    (ffi_text,) = [lf.text for lf in libffi.license_files]
    assert "Permission is hereby granted, free of charge" in ffi_text
    assert "Anthony Green" in ffi_text
    assert libffi.version == "3.4.4"
    rendered = tool.render_notices([openssl, libffi])
    assert "Declared license: Apache-2.0" in rendered
    assert "Declared license: MIT" in rendered
    assert f"License files: {tool.NO_LICENSE_FILE_NOTE}" not in rendered
    assert rendered.count("License files: 1") == 2


@pytest.mark.skipif(
    not any((Path(sys.base_prefix) / n).is_file() for n in ("LICENSE.txt", "LICENSE")),
    reason="this interpreter does not ship its license file in sys.base_prefix",
)
def test_real_collect_includes_the_bundled_runtime(tool: ModuleType, tmp_path: Path) -> None:
    found, problems = tool.collect_notices()
    assert problems == []
    names = {n.name for n in found}
    assert "CPython" in names
    assert ("Microsoft Visual C++ Runtime" in names) == (sys.platform == "win32")
    assert {"OpenSSL", "libffi"} <= names or sys.platform != "win32"
    out = tmp_path / "licenses"
    tool.write_output(found, out)
    assert tool.check_output(found, out) == []
    assert "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2" in (out / tool.NOTICES_NAME).read_text(
        encoding="utf-8"
    )


def test_runtime_notices_list_ucrt_and_cpython_static_libraries_on_windows(
    tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    names = [n.name for n in on_windows]
    for expected in ("Microsoft Universal C Runtime", "expat", "mpdecimal", "zlib", "xz (liblzma)"):
        assert expected in names
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    assert [n.name for n in elsewhere] == ["CPython"]


def test_ucrt_notice_is_a_note_without_license_text(tool: ModuleType) -> None:
    ucrt = tool.ucrt_notice()
    assert ucrt.license_files == []
    assert ucrt.license_note is not None
    assert "ucrtbase.dll" in ucrt.license_note
    assert "universal-crt-deployment" in ucrt.license_note
    assert "Visual Studio" not in ucrt.license_note  # no claim about which terms apply
    assert "Microsoft Software License Terms" not in ucrt.declared
    assert "Microsoft Windows component" in ucrt.declared
    assert not any(c in ucrt.directory for c in r"*/\:")
    rendered = tool.render_notices([ucrt])
    assert "NOTE: " + ucrt.license_note in rendered
    assert "License files: none included" in rendered
    # The MSVC entry keeps its own declared line.
    assert "Software License Terms" in tool.msvc_notice().declared


@pytest.mark.parametrize(
    ("function", "text", "expected"),
    [
        ("expat_version", "expat_2.8.5", "2.8.5"),
        ("mpdecimal_version", "4.0.0", "4.0.0"),
        ("zlib_version", "1.3.1", "1.3.1"),
    ],
)
def test_library_versions_come_from_the_interpreter_strings(
    tool: ModuleType, function: str, text: str, expected: str
) -> None:
    read = getattr(tool, function)
    assert read(text) == expected
    assert "TODO(source)" in read("garbage")
    assert read() != ""  # the running interpreter either reports a version or gets a TODO


def test_xz_version_is_the_cpython_pin_and_flags_other_interpreters(tool: ModuleType) -> None:
    assert tool.xz_version("3.13.17") == "5.2.5 (as pinned by CPython 3.13.17)"
    other = tool.xz_version("3.13.99")
    assert other.startswith("5.2.5")
    assert "TODO(source)" in other
    assert "3.13.99" in other


def test_static_library_notices_carry_the_upstream_texts(tool: ModuleType) -> None:
    expat = tool.expat_notice("expat_2.8.5")
    mpdecimal = tool.mpdecimal_notice("4.0.0")
    zlib = tool.zlib_notice("1.3.1")
    xz = tool.xz_notice("3.13.17")
    assert [n.license_expression for n in (expat, mpdecimal, zlib)] == [
        "MIT",
        "BSD-2-Clause",
        "Zlib",
    ]
    assert (expat.name, expat.version) == ("expat", "2.8.5")
    (expat_text,) = [lf.text for lf in expat.license_files]
    assert "Thai Open Source Software Center" in expat_text
    assert "Permission is hereby granted, free of charge" in expat_text
    (mpd_text,) = [lf.text for lf in mpdecimal.license_files]
    assert "Stefan Krah" in mpd_text
    assert "Redistributions of source code must retain" in mpd_text
    (zlib_text,) = [lf.text for lf in zlib.license_files]
    assert "Jean-loup Gailly" in zlib_text
    assert "must not be misrepresented" in zlib_text
    (xz_text,) = [lf.text for lf in xz.license_files]
    assert "liblzma is in the public domain" in xz_text
    for notice in (expat, mpdecimal, zlib, xz):
        assert not any(c in notice.directory for c in r"*/\:")
    rendered = tool.render_notices([expat, mpdecimal, zlib, xz])
    assert f"License files: {tool.NO_LICENSE_FILE_NOTE}" not in rendered
    assert rendered.count("License files: 1") == 4


def test_libffi_notice_is_pinned_to_the_cpython_externals_version(tool: ModuleType) -> None:
    libffi = tool.libffi_notice()
    assert libffi.version == "3.4.4"
    (text,) = [lf.text for lf in libffi.license_files]
    assert text.startswith("libffi - Copyright (c) 1996-2022")
