"""Tests for ``tools/third_party_licenses.py``."""

import hashlib
import importlib.util
import re
import sys
from importlib.metadata import version
from pathlib import Path, PurePosixPath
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
    # edt's wheel ships no license file; its text comes from PACKAGE_LICENSE_OVERRIDES.
    assert notices["edt"].license_files
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in text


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


@pytest.mark.parametrize("first", ["plain", "with-extra"])
def test_the_packages_of_a_requested_extra_get_notices(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    """A fictitious ``app`` needs ``solver`` twice: once plain and once with an extra."""
    site = tmp_path / "site"
    order = ["plain", "with-extra"] if first == "plain" else ["with-extra", "plain"]
    _make_dist(site, "app", [f"Requires-Dist: {name}" for name in order], {})
    _make_dist(site, "plain", ["Requires-Dist: solver"], {})
    _make_dist(site, "with-extra", ["Requires-Dist: solver[Results_File]"], {})
    _make_dist(
        site,
        "solver",
        [
            "Provides-Extra: results-file",
            "Provides-Extra: writer",
            "Provides-Extra: unused",
            "Requires-Dist: base",
            # An extra can ask for another extra of its own package.
            "Requires-Dist: solver[writer]; extra == 'results-file'",
            "Requires-Dist: hdf; extra == 'writer'",
            "Requires-Dist: old-hdf; extra == 'writer' and python_version < '3'",
            "Requires-Dist: nobody-wants-it; extra == 'unused'",
        ],
        {},
    )
    _make_dist(site, "base", [], {})
    _make_dist(site, "hdf", [], {})
    monkeypatch.syspath_prepend(str(site))
    dists, problems = tool.runtime_closure("app")
    assert problems == []
    names = [dist.metadata["Name"] for dist in dists]
    assert names == ["app", "base", "hdf", "plain", "solver", "with-extra"]


def test_a_missing_package_of_a_requested_extra_is_a_problem(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "app", ["Requires-Dist: solver[results]"], {})
    _make_dist(site, "solver", ["Requires-Dist: not-there-at-all; extra == 'results'"], {})
    monkeypatch.syspath_prepend(str(site))
    _, problems = tool.runtime_closure("app")
    assert problems == ["required distribution 'not-there-at-all' is not installed"]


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
    # The wheel-library entries (tools/notices_*.py) have their own tests.
    assert [n.name for n in on_windows if "(in cadquery-ocp-novtk)" not in n.name] == [
        "CPython",
        "Microsoft Visual C++ Runtime",
        "OpenSSL",
        "libffi",
        "expat",
        "mpdecimal",
        "zlib",
        "xz (liblzma)",
        "bzip2 (libbzip2)",
        *[component[0] for component in tool.CPYTHON_INTERNAL_COMPONENTS],
        *[n.name for n in tool.vtk_notices()],
        *[
            n.name
            for n in tool._sibling_module("notices_qt").qt_notices(
                tool.PackageNotice, tool.LicenseFile
            )
        ],
        "nanobind",
        "robin-map",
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
    with pytest.raises(ValueError, match=r"3\.x only"):
        tool.openssl_version("LibreSSL 3.8.2")  # not the Apache-2.0 OpenSSL text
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


def test_runtime_notices_list_cpython_static_libraries_on_windows(
    tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    names = [n.name for n in on_windows]
    for expected in ("expat", "mpdecimal", "zlib", "xz (liblzma)"):
        assert expected in names
    assert "bzip2 (libbzip2)" in names
    assert "Microsoft Universal C Runtime" not in names
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    assert [n.name for n in elsewhere] == ["CPython"]


def test_msvc_notice_keeps_its_declared_line(tool: ModuleType) -> None:
    assert "Software License Terms" in tool.msvc_notice().declared
    assert not hasattr(tool, "ucrt_notice")  # the UCRT is not bundled (Windows 10+ system copy)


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


def test_bzip2_notice_carries_the_upstream_license_and_the_cpython_pin(tool: ModuleType) -> None:
    bzip2 = tool.bzip2_notice("3.13.17")
    assert (bzip2.name, bzip2.version) == (
        "bzip2 (libbzip2)",
        "1.0.8 (as pinned by CPython 3.13.17)",
    )
    (text,) = [lf.text for lf in bzip2.license_files]
    assert "copyright (C) 1996-2019 Julian R Seward" in text
    assert "bzip2/libbzip2 version 1.0.8 of 13 July 2019" in text
    assert "not be misrepresented as being the original software" in text
    assert not any(c in bzip2.directory for c in r"*/\:")
    assert "TODO(source)" in tool.bzip2_version("3.13.99")
    assert "License files: 1" in tool.render_notices([bzip2])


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


@pytest.mark.parametrize(
    ("name", "expected_fragments"),
    [
        ("mimalloc", ["Copyright (c) 2018-2021 Microsoft Corporation, Daan Leijen", "MIT"]),
        (
            "SipHash24",
            ["Copyright (c) 2013  Marek Majkowski", "https://github.com/majek/csiphash/"],
        ),
        ("strtod and dtoa (David M. Gay)", ["The author of this software is David M. Gay."]),
        ("Unicode Character Database", ["UNICODE LICENSE V3", "Copyright © 1991-"]),
        ("Mersenne Twister", ["Makoto Matsumoto and Takuji Nishimura"]),
        ("cfuhash", ["Copyright (c) 2005 Don Owens"]),
        ("Global Unbounded Sequences (GUS)", ["Copyright (c) 2019,2020 Jeffrey Roberson"]),
        ("asyncio (uvloop 0.16 parts)", ["Copyright (c) 2015-2021 MagicStack Inc."]),
        ("http.cookies (Timothy O'Malley)", ["Copyright 2000 by Timothy O'Malley"]),
        ("trace (Autonomous Zones Industries)", ["Autonomous Zones Industries, Inc."]),
        ("uu codec (Lance Ellinghouse)", ["Copyright 1994 by Lance Ellinghouse"]),
        ("xmlrpc.client (Secret Labs AB)", ["Copyright (c) 1999-2002 by Secret Labs AB"]),
    ],
)
def test_cpython_internal_notices_carry_the_doc_license_rst_texts(
    tool: ModuleType, name: str, expected_fragments: list[str]
) -> None:
    by_name = {n.name: n for n in tool.cpython_internal_notices("3.13.17")}
    notice = by_name[name]
    (text,) = [lf.text for lf in notice.license_files]
    for fragment in expected_fragments:
        assert fragment in text
    assert notice.version == "as in CPython 3.13.17"
    assert "TODO(source)" not in notice.version
    assert notice.home_page == tool.CPYTHON_NOTICES_SOURCE_URL
    assert notice.declared != "not declared in package metadata"
    assert not any(c in notice.directory for c in r"*/\:")
    assert text.endswith("\n")


def test_cpython_internal_notices_are_complete_unique_and_flag_other_interpreters(
    tool: ModuleType,
) -> None:
    components = tool.CPYTHON_INTERNAL_COMPONENTS
    assert len(components) == 12
    assert len({c[0] for c in components}) == len(components)
    assert len({c[3] for c in components}) == len(components)  # distinct file names
    assert tool.cpython_internal_version("3.13.99").count("TODO(source)") == 1
    assert "3.13.99" in tool.cpython_internal_version("3.13.99")
    for notice in tool.cpython_internal_notices("3.13.99"):
        assert "TODO(source)" in notice.version
    declared = {n.name: n.declared for n in tool.cpython_internal_notices("3.13.17")}
    assert declared["mimalloc"] == "MIT"
    assert declared["Unicode Character Database"] == "Unicode License V3"
    assert declared["Global Unbounded Sequences (GUS)"] == "BSD-2-Clause"


def test_libffi_notice_is_pinned_to_the_cpython_externals_version(tool: ModuleType) -> None:
    libffi = tool.libffi_notice()
    assert libffi.version == "3.4.4"
    (text,) = [lf.text for lf in libffi.license_files]
    assert text.startswith("libffi - Copyright (c) 1996-2022")


# --- gap tests: reporting, ordering, encoding, helpers, CLI ------------------------------


def _notice(tool: ModuleType, name: str, version: str = "1.0", **kwargs: Any) -> Any:
    fields: dict[str, Any] = {
        "license_expression": None,
        "license_field": None,
        "classifiers": [],
        "home_page": None,
    }
    fields.update(kwargs)
    return tool.PackageNotice(name=name, version=version, **fields)


def test_distribution_without_any_license_metadata_is_reported_not_skipped(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "bare-root", ["Requires-Dist: bare-dep"], {})
    _make_dist(site, "bare-dep", [], {})
    monkeypatch.syspath_prepend(str(site))
    found, problems = tool.collect_notices("bare-root")
    assert problems == []
    bare = {n.name: n for n in found}["bare-dep"]
    assert bare.license_files == []
    assert bare.declared == "not declared in package metadata"
    assert bare.home_page is None
    text = tool.render_notices(found)
    assert "bare-dep 1.0 - not declared in package metadata" in text
    assert "Home page: not declared in package metadata" in text
    assert f"License files: {tool.NO_LICENSE_FILE_NOTE}" in text


def test_main_lists_entries_without_license_files(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "bare-root", ["Requires-Dist: bare-dep"], {})
    _make_dist(site, "bare-dep", [], {})
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setattr(tool.platform, "python_version", lambda: tool.CPYTHON_NOTICES_FOR_PYTHON)
    monkeypatch.setattr(tool, "ROOT_DISTRIBUTION", "bare-root")
    real = tool.collect_notices
    monkeypatch.setattr(tool, "collect_notices", lambda: real("bare-root"))
    out = tmp_path / "out"
    assert tool.main([str(out), "--check"]) == 0
    captured = capsys.readouterr()
    assert "no license file in metadata: bare-dep 1.0" in captured.out
    assert "no license file in metadata: bare-root 1.0" in captured.out
    assert f"Wrote {out / tool.NOTICES_NAME}" in captured.out
    assert captured.err == ""


def test_main_exit_codes_and_messages(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    good = _notice(tool, "good", license_expression="MIT")
    monkeypatch.setattr(tool, "collect_notices", lambda: ([good], []))
    out = tmp_path / "out"
    assert tool.main([str(out)]) == 0
    assert "1 entries, 0 with license files" in capsys.readouterr().out
    # Problems from collection fail the run (exit 1) and go to stderr.
    monkeypatch.setattr(tool, "collect_notices", lambda: ([good], ["boom"]))
    assert tool.main([str(tmp_path / "out2")]) == 1
    assert "error: boom" in capsys.readouterr().err
    # --check turns a tampered output into a failure; a refusal returns 1 before writing.
    monkeypatch.setattr(tool, "collect_notices", lambda: ([], []))
    assert tool.main([str(tmp_path / "out3"), "--check"]) == 1
    assert "no third-party packages found" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exit_info:
        tool.main([])
    assert exit_info.value.code == 2


def test_main_without_arguments_reads_sys_argv(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "collect_notices", lambda: ([], []))
    monkeypatch.setattr(sys, "argv", ["third_party_licenses.py", str(tmp_path / "viaargv")])
    assert tool.main() == 0
    assert (tmp_path / "viaargv" / tool.NOTICES_NAME).is_file()


def test_check_output_reports_missing_empty_and_stale_output(
    tool: ModuleType, tmp_path: Path
) -> None:
    n = _notice(tool, "pkg", license_expression="MIT")
    empty_dir = tmp_path / "none"
    empty_dir.mkdir()
    (problem,) = tool.check_output([n], empty_dir)
    assert "missing or empty" in problem
    (empty_dir / tool.NOTICES_NAME).write_bytes(b"")
    assert "missing or empty" in tool.check_output([n], empty_dir)[0]
    out = tmp_path / "out"
    tool.write_output([n], out)
    assert tool.check_output([n], out) == []
    (out / tool.NOTICES_NAME).write_text("stale\n", encoding="utf-8")
    assert any("differs" in p for p in tool.check_output([n], out))
    out2 = tmp_path / "out2"
    tool.write_output([], out2)
    assert "no third-party packages found" in tool.check_output([], out2)


def test_check_output_reports_a_missing_license_copy(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "copy-pkg", ["License-File: LICENSE"], {"licenses/LICENSE": "text"})
    monkeypatch.syspath_prepend(str(site))
    found, _ = tool.collect_notices("copy-pkg")
    out = tmp_path / "out"
    tool.write_output(found, out)
    next(p for p in (out / tool.PACKAGES_DIRNAME).rglob("LICENSE")).unlink()
    assert any("missing or differs" in p for p in tool.check_output(found, out))


def test_collect_notices_sorts_by_name_ignoring_case_and_is_stable(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site, "zroot", ["Requires-Dist: Beta", "Requires-Dist: alpha", "Requires-Dist: Gamma"], {}
    )
    for name in ("Beta", "alpha", "Gamma"):
        _make_dist(site, name, [], {})
    monkeypatch.syspath_prepend(str(site))
    first, _ = tool.collect_notices("zroot")
    second, _ = tool.collect_notices("zroot")
    assert [n.name for n in first] == ["alpha", "Beta", "Gamma", "zroot"]
    assert tool.render_notices(first) == tool.render_notices(second)


def test_duplicate_requirements_yield_one_notice(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site,
        "dup-root",
        ["Requires-Dist: shared", "Requires-Dist: Shared", "Requires-Dist: mid"],
        {},
    )
    _make_dist(site, "mid", ["Requires-Dist: shared", "Requires-Dist: dup-root"], {})
    _make_dist(site, "shared", ["License-Expression: MIT"], {})
    monkeypatch.setattr(sys, "path", [str(site), *sys.path])
    found, problems = tool.collect_notices("dup-root")
    assert problems == []
    assert sorted(n.name for n in found) == ["dup-root", "mid", "shared"]


def test_license_files_are_not_duplicated_and_come_in_a_fixed_order(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site,
        "multi",
        ["License-File: LICENSE", "License-File: missing-declared.txt"],
        {
            "licenses/LICENSE": "a",
            "licenses/sub/B.txt": "b",
            "licenses/A.txt": "c",
            "COPYING": "d",
            "NOTICE": "e",
            "RECORD": "not a license",
        },
    )
    monkeypatch.syspath_prepend(str(site))
    (notice,) = tool.collect_notices("multi")[0]
    paths = [lf.relative_path for lf in notice.license_files]
    # Declared first, then the licenses/ tree sorted, then top-level license-like files.
    assert paths == [
        "licenses/LICENSE",
        "licenses/A.txt",
        "licenses/sub/B.txt",
        "COPYING",
        "NOTICE",
    ]


def test_license_files_older_wheels_keep_them_at_the_top_level(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "oldwheel", ["License-File: LICENSE"], {"LICENSE": "top"})
    monkeypatch.syspath_prepend(str(site))
    (notice,) = tool.collect_notices("oldwheel")[0]
    assert [lf.relative_path for lf in notice.license_files] == ["LICENSE"]


def test_license_text_is_copied_byte_for_byte_and_decoded_leniently(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    raw = b"Copyright \xc2\xa9 Zo\xc3\xab\r\nline two \xff\xfe bad bytes\r\n"
    _make_dist(site, "enc", ["License-File: LICENSE"], {})
    info = site / "enc-1.0.dist-info"
    (info / "licenses").mkdir()
    (info / "licenses" / "LICENSE").write_bytes(raw)
    monkeypatch.syspath_prepend(str(site))
    found, _ = tool.collect_notices("enc")
    assert found[0].license_files[0].content == raw
    assert found[0].license_files[0].encoding == "cp1252"  # not valid UTF-8
    out = tmp_path / "out"
    tool.write_output(found, out)
    copy = out / tool.PACKAGES_DIRNAME / "enc-1.0" / "licenses" / "LICENSE"
    assert copy.read_bytes() == raw  # verbatim, CRLF and invalid bytes included
    assert tool.check_output(found, out) == []
    data = (out / tool.NOTICES_NAME).read_bytes()
    data.decode("utf-8")  # the notices file is valid UTF-8
    # The raw text is not valid UTF-8, so it is shown decoded as Windows-1252 (and says so).
    assert "Copyright \u00c2\u00a9 Zo\u00c3\u00ab".encode() in data
    assert "two \u00ff\u00fe bad".encode() in data
    assert b"\xef\xbf\xbd" not in data  # no U+FFFD
    assert b"\r" not in data  # CRLF is normalized to LF in the notices file only
    assert b"cp1252-encoded" in data


def test_notices_file_is_utf8_with_lf_newlines_and_ends_with_one_newline(
    tool: ModuleType, tmp_path: Path
) -> None:
    n = _notice(tool, "caf\u00e9", license_expression="MIT", home_page="https://example.invalid")
    out = tmp_path / "out"
    tool.write_output([n], out)
    data = (out / tool.NOTICES_NAME).read_bytes()
    assert "caf\u00e9 1.0".encode() in data
    assert b"\r" not in data
    assert data.endswith(b"\n")
    assert not data.endswith(b"\n\n")


def test_render_notices_is_deterministic_and_keeps_the_given_order(tool: ModuleType) -> None:
    a = _notice(tool, "a", license_expression="MIT")
    b = _notice(tool, "b", license_expression="MIT")
    assert tool.render_notices([a, b]) == tool.render_notices([a, b])
    text = tool.render_notices([b, a])
    assert text.index("b 1.0 - MIT") < text.index("a 1.0 - MIT")
    assert "Entries: 2" in text
    assert tool.render_notices([]).endswith("INDEX\n")


def test_declared_line_variants(tool: ModuleType) -> None:
    long_text = "x" * 200
    multi = "Line one\nline two"
    n = _notice(
        tool, "n", license_expression="MIT", license_field="BSD", classifiers=["License :: A"]
    )
    assert n.declared == "MIT; BSD; License :: A"
    assert (
        _notice(tool, "n", license_field=long_text).declared == "see the License field text below"
    )
    assert _notice(tool, "n", license_field=multi).declared == "see the License field text below"
    assert _notice(tool, "n", license_field="BSD").declared == "BSD"
    rendered = tool.render_notices([_notice(tool, "n", license_field=multi)])
    assert "--- text of the License field of the package metadata ---" in rendered
    assert multi in rendered


def test_license_note_none_for_mixed_files_and_text_expressions(tool: ModuleType) -> None:
    lf_ref = tool.LicenseFile("licenses/LicenseRef-X.txt", b"x")
    lf_mit = tool.LicenseFile("licenses/LICENSE", b"y")
    mixed = _notice(tool, "m", license_expression="GPL-3.0-only", license_files=[lf_ref, lf_mit])
    assert mixed.license_note is None
    texty = _notice(tool, "t", license_field="a\nb", license_files=[lf_ref])
    assert texty.license_note is None
    no_expr = _notice(tool, "e", license_files=[lf_ref])
    assert no_expr.license_note is None


def test_home_page_falls_back_to_project_urls(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site,
        "urls",
        ["Project-URL: Docs, https://docs.invalid", "Project-URL: Source, https://src.invalid"],
        {},
    )
    _make_dist(site, "nourls", ["Project-URL: Docs, https://docs.invalid"], {})
    _make_dist(
        site,
        "hp",
        ["Home-page: https://hp.invalid", "Project-URL: Homepage, https://other.invalid"],
        {},
    )
    monkeypatch.syspath_prepend(str(site))
    assert tool.collect_notices("urls")[0][0].home_page == "https://src.invalid"
    assert tool.collect_notices("nourls")[0][0].home_page is None
    assert tool.collect_notices("hp")[0][0].home_page == "https://hp.invalid"


def test_local_installs_are_followed_but_not_listed(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(
        site,
        "ws-root",
        ["Requires-Dist: remote", "Requires-Dist: badjson", "Requires-Dist: archive"],
        {"direct_url.json": '{"url": "file:///x", "dir_info": {}}'},
    )
    _make_dist(site, "remote", [], {})
    _make_dist(site, "badjson", [], {"direct_url.json": "{not json"})
    _make_dist(
        site, "archive", [], {"direct_url.json": '{"url": "file:///x.whl", "archive_info": {}}'}
    )
    monkeypatch.syspath_prepend(str(site))
    found, problems = tool.collect_notices("ws-root")
    assert problems == []
    assert sorted(n.name for n in found) == ["archive", "badjson", "remote"]


def test_unparsable_requirement_is_a_problem(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "badreq", ["Requires-Dist: !!! not a requirement"], {})
    monkeypatch.syspath_prepend(str(site))
    _, problems = tool.collect_notices("badreq")
    assert any("unparsable requirement" in p and "badreq" in p for p in problems)


def test_distribution_not_on_a_file_system_has_no_license_files(tool: ModuleType) -> None:
    class Fake:
        _path = None

    assert tool._license_files(Fake()) == []

    class Gone:
        _path = Path("does-not-exist.dist-info")

    assert tool._license_files(Gone()) == []


@pytest.mark.parametrize(
    ("version_string", "expected"),
    [
        ("OpenSSL 3.5.9 29 Sep 2026", "3.5.9"),
        ("OpenSSL 3.0.0-alpha1 1 Jan 2020", "3.0.0"),
        ("OpenSSL 3.4.1+quic 11 Feb 2025", "3.4.1"),
        ("OpenSSL 3.5.9", "3.5.9"),
        ("OpenSSL 3.12.100 x", "3.12.100"),
        ("OpenSSL 3.5 29 Sep 2026", "3.5"),  # no patch component
    ],
)
def test_openssl_version_unusual_strings(
    tool: ModuleType, version_string: str, expected: str
) -> None:
    assert tool.openssl_version(version_string) == expected


@pytest.mark.parametrize(
    "version_string",
    [
        "OpenSSL 1.1.1w  11 Sep 2023",
        "OpenSSL 4.0.0 1 Jan 2027",
        "OpenSSL 2.0.0",
        "LibreSSL 3.8.2",
        "openssl 3.5.9",  # the match is case sensitive
        " OpenSSL 3.5.9",  # and anchored at the start
        "OpenSSL 3",
        "",
    ],
)
def test_openssl_version_fails_loudly_outside_the_covered_series(
    tool: ModuleType, version_string: str
) -> None:
    with pytest.raises(ValueError, match=r"OpenSSL 3\.x only"):
        tool.openssl_version(version_string)
    with pytest.raises(ValueError, match=r"OpenSSL 3\.x only"):
        tool.openssl_notice(version_string)


def test_openssl_version_without_the_ssl_module(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ssl", None)  # makes ``import ssl`` raise ImportError
    assert tool.openssl_version() == "3.x"
    assert tool.openssl_notice().version == "3.x"


@pytest.mark.parametrize(
    ("function", "module", "unknown"),
    [
        ("expat_version", "pyexpat", "EXPAT_VERSION_UNKNOWN"),
        ("mpdecimal_version", "decimal", "MPDECIMAL_VERSION_UNKNOWN"),
        ("zlib_version", "zlib", "ZLIB_VERSION_UNKNOWN"),
    ],
)
def test_library_versions_without_the_module_or_attribute(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    function: str,
    module: str,
    unknown: str,
) -> None:
    read = getattr(tool, function)
    monkeypatch.setitem(sys.modules, module, None)
    assert read() == getattr(tool, unknown)
    monkeypatch.setitem(sys.modules, module, ModuleType(module))  # module without the attribute
    assert read() == getattr(tool, unknown)


@pytest.mark.parametrize(
    ("function", "text", "expected"),
    [
        ("expat_version", "expat_2.8.5-rc1", "2.8.5"),
        ("expat_version", "expat_2.8", None),
        ("mpdecimal_version", "4.0.0 extra", "4.0.0"),
        ("mpdecimal_version", " 4.0.0", None),
        ("mpdecimal_version", "", None),
        ("zlib_version", "1.3", "1.3"),
        ("zlib_version", "1.3.1.zlib-ng", "1.3.1"),
        ("zlib_version", "v1.3.1", None),
    ],
)
def test_library_version_parsing_edge_cases(
    tool: ModuleType, function: str, text: str, expected: str | None
) -> None:
    result = getattr(tool, function)(text)
    if expected is None:
        assert "TODO(source)" in result
    else:
        assert result == expected


def test_runtime_notices_report_a_missing_cpython_license_only_on_windows(
    tool: ModuleType, tmp_path: Path
) -> None:
    on_windows, problems = tool.runtime_notices(str(tmp_path), windows=True)
    assert problems
    assert "CPython" not in [n.name for n in on_windows]
    assert "OpenSSL" in [n.name for n in on_windows]
    elsewhere, no_problems = tool.runtime_notices(str(tmp_path), windows=False)
    assert elsewhere == []
    assert no_problems == []


def test_cpython_notice_falls_back_to_the_license_file_without_extension(
    tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE").write_text("psf\n")
    notice, problems = tool.cpython_notice(str(tmp_path))
    assert problems == []
    assert notice is not None
    assert notice.license_files[0].relative_path == "LICENSE"


def _blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def test_edt_license_files_are_the_upstream_texts_of_tag_3_1_2(notices: dict[str, Any]) -> None:
    # Blob SHAs of COPYING and COPYING.LESSER at the tag 3.1.2 of
    # seung-lab/euclidean-distance-transform-3d (GitHub contents API).
    expected = {
        "COPYING": "94a9ed024d3859793618152ea559a168bbcbb5e2",
        "COPYING.LESSER": "79b8aa7944ba5a287091d0263b35de89dcb80d1f",
    }
    notice = notices["edt"]
    got = {lf.relative_path: _blob_sha1(lf.content) for lf in notice.license_files}
    assert got == expected
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in notice.license_files[1].text


def test_license_override_is_used_only_without_own_files_and_for_the_exact_version(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _make_dist(site, "root-pkg", ["Requires-Dist: bare", "Requires-Dist: own"], {})
    _make_dist(site, "bare", ["License: LGPL-3.0"], {})
    _make_dist(site, "own", ["License-File: LICENSE"], {"licenses/LICENSE": "own text\n"})
    monkeypatch.syspath_prepend(str(site))
    text = (("COPYING", "override text\n"),)
    overrides = {("bare", "1.0"): text, ("own", "1.0"): text, ("other", "9.9"): text}
    monkeypatch.setattr(tool, "PACKAGE_LICENSE_OVERRIDES", overrides)
    found, problems = tool.collect_notices("root-pkg")
    assert problems == []
    by_name = {n.name: n for n in found}
    assert [lf.text for lf in by_name["bare"].license_files] == ["override text\n"]
    assert [lf.text for lf in by_name["own"].license_files] == ["own text\n"]
    monkeypatch.setattr(tool, "PACKAGE_LICENSE_OVERRIDES", {("bare", "2.0"): text})
    found, _ = tool.collect_notices("root-pkg")
    assert {n.name: n for n in found}["bare"].license_files == []


def test_openssl_notice_names_the_cpython_dlls_not_the_x64_pair(tool: ModuleType) -> None:
    # PR #164 (CI runs 47696240829, 47697757220): the bundle's libcrypto-3.dll / libssl-3.dll
    # come from CPython's DLLs folder; the -x64 pair is MySQL's, not CPython's, and not covered.
    doc = tool.openssl_notice.__doc__ or ""
    assert "libcrypto-3.dll" in doc
    assert "libssl-3.dll" in doc
    assert "-x64" not in doc
    assert "libcrypto-3*" not in (tool.__doc__ or "")


def test_directory_name_is_sanitized_whatever_the_version_label_says(
    tool: ModuleType, tmp_path: Path
) -> None:
    label = 'TODO(source): as in 3.13.17, Doc/license.rst, section "x" ' + "y" * 300
    lf = tool.LicenseFile("LICENSE", b"text")
    notice = _notice(tool, "demo", label, license_files=[lf])
    assert not any(c in notice.directory for c in '*/\\:"<>|?')
    assert len(notice.directory) <= 80
    assert _notice(tool, "demo", label + "z").directory != notice.directory
    assert _notice(tool, "demo", "1.2.3").directory == "demo-1.2.3"  # plain names unchanged
    out = tmp_path / "out"
    tool.write_output([notice], out)
    assert tool.check_output([notice], out) == []


def test_slash_in_label_does_not_crash_write_and_check(tool: ModuleType, tmp_path: Path) -> None:
    lf = tool.LicenseFile("LICENSE", b"a")
    version = "TODO(source): CPython 3.13.18 differs, see Doc/license.rst"
    notice = _notice(tool, "mimalloc", version, license_files=[lf])
    assert "/" not in notice.directory
    out = tmp_path / "out"
    tool.write_output([notice], out)
    assert tool.check_output([notice], out) == []
    assert "Doc/license.rst" in tool.render_notices([notice])  # label text is kept as is


def test_rendered_notices_use_lf_and_decode_cp1252_but_copies_stay_byte_exact(
    tool: ModuleType, tmp_path: Path
) -> None:
    crlf = b"line one\r\nline two\r\n"
    cp1252 = "Copyright © Café \u20acquoted\u20ac\r\n".encode("cp1252")
    utf8 = "Café — ok\n".encode()
    files = [
        tool.LicenseFile("crlf.txt", crlf),
        tool.LicenseFile("win.txt", cp1252),
        tool.LicenseFile("utf8.txt", utf8),
    ]
    assert [f.encoding for f in files] == ["utf-8", "cp1252", "utf-8"]
    notice = _notice(tool, "demo", license_files=files)
    rendered = tool.render_notices([notice])
    assert "\r" not in rendered
    assert "�" not in rendered
    assert "line one\nline two" in rendered
    assert "Copyright © Café \u20acquoted\u20ac" in rendered
    assert "Café — ok" in rendered
    assert "--- win.txt --- (file is cp1252-encoded" in rendered
    assert "--- utf8.txt ---\n" in rendered
    out = tmp_path / "out"
    tool.write_output([notice], out)
    base = out / tool.PACKAGES_DIRNAME / notice.directory
    assert (base / "crlf.txt").read_bytes() == crlf
    assert (base / "win.txt").read_bytes() == cp1252
    assert tool.check_output([notice], out) == []
    assert b"\r" not in (out / tool.NOTICES_NAME).read_bytes()


def _flat(text: str) -> str:
    """``text`` with every run of white space (line breaks included) as one blank."""
    return " ".join(text.split())


def test_documentation_credits_quote_the_embedded_license_texts(tool: ModuleType) -> None:
    ocp = tool._sibling_module("notices_ocp")
    ftl = _flat(ocp._FREETYPE_FTL_TXT.text)
    ijg = _flat(ocp._LIBJPEG_TURBO_README_IJG.text)
    occt = _flat(ocp._OCCT_OCCT_LGPL_EXCEPTION_TXT.text)
    # The clauses that require the statements, as written in the embedded texts.
    assert (
        "Redistribution in binary form must provide a disclaimer that states that the "
        "software is based in part of the work of the FreeType Team, in the distribution "
        "documentation." in ftl
    )
    template = (
        "Portions of this software are copyright © <year> The FreeType Project "
        "(www.freetype.org). All rights reserved."
    )
    assert template in ftl
    assert (
        "(2) If only executable code is distributed, then the accompanying documentation "
        'must state that "this software is based in part on the work of the Independent '
        'JPEG Group".' in ijg
    )
    assert (
        "provided that you give prominent notice in supporting documentation to this code "
        "that it makes use of or is based on facilities provided by the Open CASCADE "
        "Technology software." in occt
    )
    statements = [statement for statement, _ in tool.DOCUMENTATION_CREDITS]
    assert statements == [
        "This software is based in part on the work of the FreeType Team.",
        template.replace("<year>", "2022"),
        template.replace("<year>", "2026"),
        "This software is based in part on the work of the Independent JPEG Group.",
        "This software makes use of facilities provided by the Open CASCADE Technology software.",
    ]


def test_documentation_credits_open_the_notices_and_match_the_docs_page(
    tool: ModuleType,
) -> None:
    text = tool.render_notices([])
    credits_end = text.index("ABOUT THIS FILE")
    assert text.startswith("THIRD-PARTY NOTICES\n\nACKNOWLEDGEMENTS\n")
    page = (TOOL.parents[1] / "docs" / "third-party-credits.md").read_text(encoding="utf-8")
    bullets = [line[2:] for line in page.splitlines() if line.startswith("- ")]
    statements = [statement for statement, _ in tool.DOCUMENTATION_CREDITS]
    assert bullets == statements
    for statement, required_by in tool.DOCUMENTATION_CREDITS:
        assert f"  {statement}\n    Required by: {required_by}.\n" in text[:credits_end]
    readme = (TOOL.parents[1] / "README.md").read_text(encoding="utf-8")
    assert "docs/third-party-credits.md" in readme


def test_documentation_credit_years_name_the_bundled_freetype_versions(tool: ModuleType) -> None:
    ocp = tool._sibling_module("notices_ocp")
    qt = tool._sibling_module("notices_qt")
    ocp_freetype = next(c for c in ocp.COMPONENTS if c.name == "FreeType")
    qt_freetype = next(tp for tp in qt.THIRD_PARTY if tp.key == "freetype")
    by_year = {s.split("© ")[1][:4]: r for s, r in tool.DOCUMENTATION_CREDITS if "©" in s}
    assert f"FreeType {ocp_freetype.version} in cadquery-ocp-novtk" in by_year["2022"]
    assert f"FreeType {qt_freetype.version} in Qt" in by_year["2026"]
    assert "FreeType 2.14.3 vendored by VTK" in by_year["2026"]


def test_pyside6_wheels_without_files_in_the_bundle_are_left_out(
    tool: ModuleType, notices: dict[str, Any]
) -> None:
    assert {"pyside6-addons", "pyside6-pdf", "pyside6-webengine"} == tool.NOT_IN_BUNDLE
    assert "pyside6_addons" not in notices
    assert "pyside6_pdf" not in notices
    assert "pyside6_webengine" not in notices
    assert "pyside6_essentials" in notices
    assert "pyside6" in notices


def test_windows_build_pin_matches_the_cpython_notices(tool: ModuleType) -> None:
    """The interpreter pinned in build-windows.yml is the one the CPython notices describe."""
    workflow = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "build-windows.yml"
    text = workflow.read_text(encoding="utf-8")
    for name in ("PYTHON_BUILD_VERSION", "UV_PYTHON"):
        match = re.search(rf'^\s+{name}: "([^"]+)"', text, re.MULTILINE)
        assert match is not None, f"{name} is not set in build-windows.yml"
        assert match.group(1) == tool.CPYTHON_NOTICES_FOR_PYTHON, name


def test_output_is_written_and_checked_in_a_directory_deeper_than_max_path(
    tool: ModuleType, tmp_path: Path
) -> None:
    # Windows refuses paths of 260 characters or more unless they carry the extended-length
    # prefix; a deep checkout plus packages/<name>/<file> passes that limit (3.13.18 run).
    deep = tmp_path.joinpath(*["d" * 40] * 6)
    out = deep / "licenses"
    found = [*tool.cpython_internal_notices("3.13.99"), tool.xz_notice("3.13.99")]
    longest = max(
        len(str(out / tool.PACKAGES_DIRNAME / n.directory / lf.relative_path))
        for n in found
        for lf in n.license_files
    )
    assert longest > 260
    tool.write_output(found, out)
    assert tool.check_output(found, out) == []
    for n in found:
        for lf in n.license_files:
            copy = out / tool.PACKAGES_DIRNAME / n.directory / lf.relative_path
            assert tool._fs(copy).read_bytes() == lf.content


def test_directories_of_interpreter_labelled_entries_do_not_depend_on_the_interpreter(
    tool: ModuleType,
) -> None:
    pinned = tool.cpython_internal_notices(tool.CPYTHON_NOTICES_FOR_PYTHON)
    other = tool.cpython_internal_notices("3.13.99")
    assert [n.directory for n in pinned] == [n.directory for n in other]
    assert all(len(n.directory) <= 60 for n in other)
    assert tool.xz_notice("3.13.99").directory == tool.xz_notice().directory
    assert tool.bzip2_notice("3.13.99").directory == tool.bzip2_notice().directory
    assert len({n.directory for n in other}) == len(other)


def test_main_reports_an_unwritable_output_as_an_error_not_a_traceback(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("cannot write")

    monkeypatch.setattr(tool, "write_output", refuse)
    assert tool.main([str(tmp_path / "out")]) == 1
    assert "error: cannot write" in capsys.readouterr().err


def test_main_warns_when_the_interpreter_is_not_the_one_the_notices_were_written_for(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(tool.platform, "python_version", lambda: "3.13.99")
    tool.main([str(tmp_path / "out")])
    err = capsys.readouterr().err
    assert "warning: running CPython 3.13.99" in err
    assert tool.CPYTHON_NOTICES_FOR_PYTHON in err


def _inventory(names: list[str]) -> dict[str, Any]:
    files = [{"path": f"_internal/{name}"} for name in names]
    return {"groups": [{"owner": "(none)", "files": files}, {"owner": "numpy 2", "files": []}]}


def test_cpython_bundle_files_match_when_every_file_is_assigned(tool: ModuleType) -> None:
    names = [n.upper() if n.endswith(".dll") else n for n in tool.CPYTHON_BUNDLE_FILES]
    assert tool.cpython_bundle_file_problems(_inventory(names)) == []


def test_cpython_bundle_file_without_a_notice_is_reported(tool: ModuleType) -> None:
    names = [*tool.CPYTHON_BUNDLE_FILES, "_newmodule.pyd", "libnew-1.dll"]
    problems = tool.cpython_bundle_file_problems(_inventory(names))
    assert len(problems) == 2
    assert any("_newmodule.pyd" in p and "no notice assigned" in p for p in problems)
    assert any("libnew-1.dll" in p for p in problems)


def test_cpython_bundle_notice_for_a_file_not_shipped_is_reported(tool: ModuleType) -> None:
    names = [n for n in tool.CPYTHON_BUNDLE_FILES if n != "_lzma.pyd"]
    problems = tool.cpython_bundle_file_problems(_inventory(names))
    assert problems == ["_lzma.pyd: assigned a notice but not in the bundle inventory"]


def test_cpython_bundle_ownerless_file_outside_internal_is_reported(tool: ModuleType) -> None:
    sub = {"groups": [{"owner": "(none)", "files": [{"path": "_internal/sub/x.dll"}]}]}
    assert any("outside _internal" in p for p in tool.cpython_bundle_file_problems(sub))


def _lgpl_section(tool: ModuleType) -> str:
    """The LGPL section as it stands in the rendered notices file."""
    text: str = tool.render_notices([])
    start = text.index(tool.LGPL_HEADING)
    assert start < text.index("ABOUT THIS FILE") < text.index("INDEX")
    return text[start : text.index("ABOUT THIS FILE")]


def _lgpl_entry(section: str, title: str) -> str:
    return section.split(f"\n{title}\n", 1)[1].split("\n\n", 1)[0].rstrip() + "\n"


def test_lgpl_section_lists_each_library_with_the_installed_or_pinned_version(
    tool: ModuleType,
) -> None:
    qt = tool._sibling_module("notices_qt")
    ocp = tool._sibling_module("notices_ocp")
    section = _lgpl_section(tool)
    assert "TODO" not in section

    entry = _lgpl_entry(section, "Qt, PySide6 and shiboken6")
    qt_runtime = importlib.import_module("PySide6.QtCore").qVersion()
    assert qt_runtime == qt.QT_VERSION
    assert (
        f"Version: Qt {qt_runtime}, PySide6 {version('PySide6')}, "
        f"shiboken6 {version('shiboken6')}\n"
    ) in entry
    assert "License: LGPL-3.0-only OR" in entry
    for repo in ("qtbase", "qtsvg", "qttranslations"):
        assert f"https://github.com/qt/{repo}/tree/v{qt_runtime}\n" in entry
    assert f"https://github.com/pyside/pyside-setup/tree/v{version('PySide6')}\n" in entry
    for path in ("PySide6\\*.py", "PySide6\\support\\*.py", "shiboken6\\*.py"):
        assert f"    _internal\\{path}\n" in entry
    # The modules are loose files since #1725; nothing may say that they are in the executables.
    assert ".exe" not in section
    assert "executable" not in section

    occt = next(c for c in ocp.COMPONENTS if c.name == "Open CASCADE Technology")
    assert version(ocp.WHEEL).startswith(f"{occt.version}.")
    entry = _lgpl_entry(section, "Open CASCADE Technology (OCCT)")
    assert f"Version: {occt.version}\n" in entry
    assert "License: LGPL-2.1-only WITH OCCT-exception-1.0\n" in entry
    assert f"/OCCT/tree/V{occt.version.replace('.', '_')}\n" in entry
    assert f"/blob/v{version(ocp.WHEEL)}/patches/occt-{occt.version}/" in entry
    assert f"/ocp-build-system/tree/v{version(ocp.WHEEL)}\n" in entry
    assert "_internal\\cadquery_ocp_novtk.libs\\TK*.dll\n" in entry

    entry = _lgpl_entry(section, "edt")
    assert f"Version: {version('edt')}\n" in entry
    assert "License: LGPL-3.0-or-later\n" in entry
    assert f"/euclidean-distance-transform-3d/tree/{version('edt')}\n" in entry


@pytest.mark.parametrize(
    ("distribution_name", "title"),
    [
        ("PySide6", "Qt, PySide6 and shiboken6"),
        ("shiboken6", "Qt, PySide6 and shiboken6"),
        ("cadquery-ocp-novtk", "Open CASCADE Technology (OCCT)"),
        ("edt", "edt"),
    ],
)
def test_lgpl_section_gives_no_address_for_a_version_that_was_not_checked(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, distribution_name: str, title: str
) -> None:
    real = tool.installed_version
    monkeypatch.setattr(
        tool,
        "installed_version",
        lambda name: "99.0" if name == distribution_name else real(name),
    )
    entry = _lgpl_entry(_lgpl_section(tool), title)
    assert tool.LGPL_SOURCE_NOT_CHECKED in entry
    assert "https://" not in entry
    if distribution_name in ("PySide6", "shiboken6"):
        assert f"Version: Qt {tool.LGPL_QT_VERSION_UNKNOWN}," in entry


def _lgpl_bundle_names(tool: ModuleType) -> list[str]:
    """One file name per pattern of the LGPL section that the native inventory can hold."""
    return [
        pattern.replace("*", "x").removeprefix("_internal/")
        for lib in tool.lgpl_libraries()
        for pattern in lib.files
        if not pattern.endswith(".py")  # the inventory lists no .py files
    ]


def test_lgpl_files_are_found_in_a_bundle_that_has_them(tool: ModuleType) -> None:
    assert tool.lgpl_bundle_file_problems(_inventory(_lgpl_bundle_names(tool))) == []


def test_lgpl_file_missing_from_the_bundle_is_reported(tool: ModuleType) -> None:
    names = [n for n in _lgpl_bundle_names(tool) if not n.startswith("edt.")]
    # A file of the same name in another folder does not count.
    problems = tool.lgpl_bundle_file_problems(_inventory([*names, "sub/edt.x.pyd"]))
    assert len(problems) == 1
    assert problems[0].startswith("_internal/edt.*.pyd: named in the LGPL section but not in")


@pytest.mark.parametrize(
    ("pattern", "names"),
    [
        ("_internal/PySide6/*.py", {"PySide6/__init__.py"}),
        (
            "_internal/PySide6/support/*.py",
            {"PySide6/support/__init__.py", "PySide6/support/deprecated.py"},
        ),
        ("_internal/shiboken6/*.py", {"shiboken6/__init__.py"}),
    ],
)
def test_lgpl_python_files_are_compared_with_the_loose_module_check(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, pattern: str, names: set[str]
) -> None:
    loose = tool._sibling_module("check_bundle_loose_modules")
    left = tuple(name for name in loose.REQUIRED_FILES if name not in names)
    assert len(left) == len(loose.REQUIRED_FILES) - len(names)
    monkeypatch.setattr(loose, "REQUIRED_FILES", left)
    problems = tool.lgpl_bundle_file_problems(_inventory(_lgpl_bundle_names(tool)))
    assert len(problems) == 1
    assert problems[0].startswith(f"{pattern}: named in the LGPL section but not in")


def test_lgpl_section_covers_every_file_of_the_loose_module_check(tool: ModuleType) -> None:
    loose = tool._sibling_module("check_bundle_loose_modules")
    patterns = [pattern for lib in tool.lgpl_libraries() for pattern in lib.files]
    for name in loose.REQUIRED_FILES:
        path = PurePosixPath("_internal") / name
        assert any(path.match(pattern) for pattern in patterns), name
