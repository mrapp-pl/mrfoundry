"""Tests for ``tools/compare_bundles.py`` (fake bundles in ``tmp_path``)."""

import errno
import hashlib
import importlib.util
import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "compare_bundles.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("compare_bundles", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


def _put(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def bundles(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        _put(root, "mrfoundry.exe", b"same")
        _put(root, "_internal/lib/same.dll", b"dll")
    _put(a, "_internal/x.pyd", b"AAAA0000")
    _put(b, "_internal/x.pyd", b"AAAB0001")  # same size, bytes 3 and 7 differ
    _put(a, "_internal/y.pyz", b"short")
    _put(b, "_internal/y.pyz", b"longer content")  # sizes differ
    _put(a, "only_a.txt", b"a")
    _put(b, "sub/only_b", b"bb")
    return a, b


def test_compare_classifies_files(tool: ModuleType, bundles: tuple[Path, Path]) -> None:
    result = tool.compare(*bundles)
    assert result.identical == ["_internal/lib/same.dll", "mrfoundry.exe"]
    by_path = {d.path: d for d in result.different}
    assert sorted(by_path) == ["_internal/x.pyd", "_internal/y.pyz"]
    pyd = by_path["_internal/x.pyd"]
    assert (pyd.differing_bytes, pyd.first_difference_offset) == (2, 3)
    assert pyd.a.sha256 == hashlib.sha256(b"AAAA0000").hexdigest()
    assert pyd.b.size == 8
    pyz = by_path["_internal/y.pyz"]
    assert (pyz.differing_bytes, pyz.first_difference_offset) == (None, None)
    assert list(result.missing) == ["only_a.txt"]
    assert result.missing["only_a.txt"].size == 1
    assert list(result.extra) == ["sub/only_b"]
    assert not result.is_identical


def test_identical_bundles(tool: ModuleType, tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        _put(root, "f.dll", b"x")
    result = tool.compare(a, b)
    assert result.is_identical
    assert "Bundles identical: **yes**" in tool.render_markdown(result)


def test_difference_across_chunk_boundary(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "CHUNK", 4)
    a, b = tmp_path / "a", tmp_path / "b"
    _put(a, "f.bin", b"0123456789")
    _put(b, "f.bin", b"0123X56Y89")
    (diff,) = tool.compare(a, b).different
    assert (diff.differing_bytes, diff.first_difference_offset) == (2, 4)


def test_json_and_markdown(tool: ModuleType, bundles: tuple[Path, Path]) -> None:
    result = tool.compare(*bundles)
    data = json.loads(tool.render_json(result))
    assert data["identical_bundles"] is False
    assert data["counts"] == {"identical": 2, "different": 2, "missing": 1, "extra": 1}
    assert data["different_by_extension"] == {".pyd": 1, ".pyz": 1}
    assert data["extra_by_extension"] == {"(no extension)": 1}
    assert data["missing"]["only_a.txt"]["sha256"] == hashlib.sha256(b"a").hexdigest()
    md = tool.render_markdown(result)
    assert "## Different files (2)" in md
    assert "## Only in A (missing from B) (1)" in md
    assert "## Only in B (extra) (1)" in md
    assert "`_internal/x.pyd`" in md
    assert "(sizes differ)" in md


def test_main_writes_reports_and_exit_codes(
    tool: ModuleType, bundles: tuple[Path, Path], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    a, b = (str(p) for p in bundles)
    assert tool.main([a, b, str(out)]) == 0
    assert (out / tool.JSON_NAME).is_file()
    assert (out / tool.MARKDOWN_NAME).is_file()
    assert tool.main([a, b, str(out), "--fail-on-diff"]) == 1
    assert tool.main([a, a, str(out), "--fail-on-diff"]) == 0
    assert tool.main([a, str(tmp_path / "nope"), str(out)]) == 2


def test_main_refuses_an_empty_bundle(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    _put(a, "f.dll", b"x")
    (b / "_internal" / "empty").mkdir(parents=True)  # folders, but no file
    out = tmp_path / "out"
    for args in ([a, b], [b, a], [b, b]):
        assert tool.main([str(args[0]), str(args[1]), str(out), "--fail-on-diff"]) == 2
        assert f"error: {b} holds no file" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("output", ["file", "file/sub"])
def test_main_refuses_an_output_path_at_or_under_a_file(
    tool: ModuleType,
    bundles: tuple[Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> None:
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")

    def no_compare(*_args: object) -> None:
        raise AssertionError("compare must not run")

    monkeypatch.setattr(tool, "compare", no_compare)
    a, b = (str(p) for p in bundles)
    assert tool.main([a, b, str(tmp_path / output)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"error: cannot create {tmp_path / output}: ")
    assert "Traceback" not in err
    assert (tmp_path / "file").read_text(encoding="utf-8") == "not a folder"


@pytest.mark.parametrize(
    ("name", "windows", "expected"),
    [
        ("plain.dll", False, "plain.dll"),
        ("plain.dll", True, "plain.dll"),
        ("zażółć.txt", False, "zażółć.txt"),
        ("zażółć.txt", True, "zażółć.txt"),
        ("bad\udcff.dll", False, "bad\\xff.dll"),  # the byte 0xff kept by surrogateescape
        ("bad\udcff.dll", True, "bad\\udcff.dll"),  # Windows escapes no byte
        ("\udcc3\udca9.dll", True, "\\udcc3\\udca9.dll"),  # not the valid name "é.dll"
        ("lone\ud800.dll", False, "lone\\ud800.dll"),
        ("lone\ud800.dll", True, "lone\\ud800.dll"),
        ("bad\\xff.dll", False, "bad\\\\xff.dll"),  # a literal backslash is doubled
    ],
)
def test_readable_escapes_names_that_are_not_valid_unicode(
    tool: ModuleType, name: str, windows: bool, expected: str
) -> None:
    assert tool.readable(name, windows=windows) == expected


def test_readable_keeps_different_names_apart(tool: ModuleType) -> None:
    names = ["bad\udcff.dll", "bad\\xff.dll", "bad\\udcff.dll", "é.dll"]
    # On POSIX os.walk never yields "\udcc3\udca9": the bytes c3 a9 decode to "é".
    for windows, extra in ((False, []), (True, ["\udcc3\udca9.dll"])):
        texts = [tool.readable(name, windows=windows) for name in names + extra]
        assert len(set(texts)) == len(texts)
        for text in texts:
            text.encode("utf-8")  # valid Unicode, no lone surrogate


def _put_non_utf8(root: Path, data: bytes = b"") -> None:
    """Create ``bad<0xff>.dll`` in ``root``, or skip where the file system refuses the name."""
    root.mkdir(parents=True, exist_ok=True)
    try:  # on Windows already os.path.join refuses the bytes
        path = os.path.join(os.fsencode(root), b"bad\xff.dll")
        with open(path, "wb") as handle:
            handle.write(data)
    except (OSError, UnicodeError) as exc:
        pytest.skip(f"the file system refuses a file name that is not UTF-8: {exc}")


@pytest.mark.parametrize(("fail_on_diff", "code"), [(False, 0), (True, 1)])
def test_main_writes_both_reports_for_a_file_name_that_is_not_utf8(
    tool: ModuleType, tmp_path: Path, fail_on_diff: bool, code: int
) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        _put(root, "ok", b"")
    _put_non_utf8(a)
    out = tmp_path / "out"
    args = [str(a), str(b), str(out)] + (["--fail-on-diff"] if fail_on_diff else [])
    assert tool.main(args) == code
    data = json.loads((out / tool.JSON_NAME).read_text(encoding="utf-8"))
    assert list(data["missing"]) == ["bad\\xff.dll"]
    assert data["missing_by_extension"] == {".dll": 1}
    md = (out / tool.MARKDOWN_NAME).read_text(encoding="utf-8")
    assert "| `bad\\xff.dll` | 0 |" in md


def test_reports_escape_non_utf8_names_in_every_list(tool: ModuleType, tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    _put_non_utf8(a, b"x")
    _put_non_utf8(b, b"y")  # different, same size
    _put(a, "bad\\xff.dll" if os.name != "nt" else "plain_a.dll", b"a")  # only in A
    _put_non_utf8(b / "sub")  # only in B
    out = tmp_path / "out"
    assert tool.main([str(a), str(b), str(out)]) == 0
    data = json.loads((out / tool.JSON_NAME).read_text(encoding="utf-8"))
    assert [d["path"] for d in data["different"]] == ["bad\\xff.dll"]
    assert data["different_by_extension"] == {".dll": 1}
    assert list(data["extra"]) == ["sub/bad\\xff.dll"]
    assert len(data["missing"]) == data["counts"]["missing"] == 1
    md = (out / tool.MARKDOWN_NAME).read_text(encoding="utf-8")
    assert "| `bad\\xff.dll` | 1 | 1 | 1 | 0 |" in md
    assert "| `sub/bad\\xff.dll` | 0 |" in md


def _link(link: Path, target: str, *, to_folder: bool = False) -> None:
    """Create ``link`` with the text ``target``, or skip where links are not available."""
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=to_folder)
    except OSError as exc:
        pytest.skip(f"links are not available: {exc}")


@pytest.fixture
def twins(tmp_path: Path) -> tuple[Path, Path]:
    """Two bundles that hold the same file ``f``."""
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        _put(root, "f", b"same")
    return a, b


@pytest.mark.parametrize(
    ("kind", "in_a", "in_b"),
    [("different", b"1", b"2"), ("missing", b"1", None), ("extra", None, b"2")],
)
def test_one_kind_of_difference_is_enough(
    tool: ModuleType,
    twins: tuple[Path, Path],
    tmp_path: Path,
    kind: str,
    in_a: bytes | None,
    in_b: bytes | None,
) -> None:
    """Each kind on its own: with several at once, one that is not counted goes unnoticed."""
    for root, data in zip(twins, (in_a, in_b), strict=True):
        if data is not None:
            _put(root, "g", data)
    result = tool.compare(*twins)
    kinds = ("different", "missing", "extra", "different_links")
    assert [name for name in kinds if getattr(result, name)] == [kind]
    assert not result.is_identical
    args = [str(path) for path in (*twins, tmp_path / "out")]
    assert tool.main([*args, "--fail-on-diff"]) == 1
    assert tool.main(args) == 0


@pytest.fixture
def unreadable(twins: tuple[Path, Path]) -> Iterator[Callable[[str], None]]:
    """Take all rights from a path in both bundles; they come back after the test."""
    changed: list[tuple[Path, int]] = []

    def lock(rel: str) -> None:
        for root in twins:
            path = root / rel
            changed.append((path, path.stat().st_mode))
            path.chmod(0)
            if os.access(path, os.R_OK):
                pytest.skip("modes do not stop this user (root or Windows)")

    yield lock
    for path, mode in changed:
        path.chmod(mode)


@pytest.mark.parametrize("locked", ["d", "d/x"])
def test_main_refuses_a_folder_or_a_file_that_cannot_be_read(
    tool: ModuleType,
    twins: tuple[Path, Path],
    unreadable: Callable[[str], None],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    locked: str,
) -> None:
    a, b = twins
    _put(a, "d/x", b"1")
    _put(b, "d/x", b"2")
    unreadable(locked)
    out = tmp_path / "out"
    assert tool.main([str(a), str(b), str(out), "--fail-on-diff"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith(f"error: cannot read {a / locked}: ")
    assert "identical" not in captured.out
    assert not (out / tool.JSON_NAME).exists()


def test_main_refuses_a_folder_that_os_walk_cannot_list(
    tool: ModuleType,
    twins: tuple[Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same as above without modes, so that it also runs as root and on Windows."""
    a, b = twins
    _put(a, "d/x", b"1")
    _put(b, "d/x", b"2")
    real_scandir = os.scandir

    def scandir(path: str) -> object:
        if os.path.basename(path) == "d":
            raise PermissionError(errno.EACCES, "Permission denied", path)
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert tool.main([str(a), str(b), str(tmp_path / "out"), "--fail-on-diff"]) == 2
    assert capsys.readouterr().err == f"error: cannot read {a / 'd'}: Permission denied\n"


def test_main_reports_links_to_folders_with_different_targets(
    tool: ModuleType, twins: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for root, target in zip(twins, ("one", "two"), strict=True):
        _put(tmp_path, f"{target}/x", target.encode())
        _link(root / "dir", os.path.join("..", target), to_folder=True)
        _link(root / "same", os.path.join("..", "one"), to_folder=True)
    out = tmp_path / "out"
    args = [str(p) for p in (*twins, out)]
    assert tool.main(args) == 0
    assert "different links 1;" in capsys.readouterr().out
    assert tool.main([*args, "--fail-on-diff"]) == 1
    data = json.loads((out / tool.JSON_NAME).read_text(encoding="utf-8"))
    assert data["identical_bundles"] is False
    assert data["counts"] == {"identical": 1, "different": 0, "missing": 0, "extra": 0}
    assert data["links"]["identical"] == 1
    (link,) = data["links"]["different"]
    assert link["path"] == "dir"
    assert link["target_a"].endswith("one")
    assert link["target_b"].endswith("two")
    md = (out / tool.MARKDOWN_NAME).read_text(encoding="utf-8")
    assert "Bundles identical: **no**" in md
    assert "1 identical, 1 different." in md
    assert "## Different links (1)" in md


@pytest.mark.parametrize("in_a", [True, False])
@pytest.mark.parametrize("target", ["gone", "l"])  # "l" leads back to itself
def test_a_link_without_a_target_in_one_bundle_is_a_difference(
    tool: ModuleType, twins: tuple[Path, Path], in_a: bool, target: str
) -> None:
    _link(twins[0 if in_a else 1] / "l", target)
    result = tool.compare(*twins)
    targets = (target, None) if in_a else (None, target)
    assert result.different_links == [tool.LinkDifference("l", *targets)]
    assert not result.is_identical
    cells = [f"`{t}`" if t else "(no such link)" for t in targets]
    assert f"| `l` | {cells[0]} | {cells[1]} |" in tool.render_markdown(result)


@pytest.mark.parametrize("winerror", [123, 1921])
def test_a_windows_error_for_a_link_without_a_target_is_a_difference(
    tool: ModuleType, twins: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, winerror: int
) -> None:
    """Windows gives these two codes with EINVAL; simulated so that it runs everywhere."""
    link = twins[0] / "l"
    _link(link, "gone")
    real_stat = Path.stat

    def stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == link and follow_symlinks:
            error = OSError(errno.EINVAL, "simulated", str(self))
            error.winerror = winerror  # type: ignore[attr-defined,unused-ignore]
            raise error
        return real_stat(self, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", stat)
    result = tool.compare(*twins)
    assert result.different_links == [tool.LinkDifference("l", "gone", None)]


def test_equal_links_are_identical_and_a_link_to_a_file_counts_as_a_file(
    tool: ModuleType, twins: tuple[Path, Path]
) -> None:
    for root in twins:
        _link(root / "gone", "nowhere")
        _link(root / "to_file", "f")
    result = tool.compare(*twins)
    assert result.is_identical
    assert result.identical == ["f", "to_file"]
    assert result.identical_links == ["gone"]


def test_main_refuses_an_entry_that_is_not_a_file_a_folder_or_a_link(
    tool: ModuleType, twins: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if sys.platform == "win32":  # also tells mypy that os.mkfifo exists below
        pytest.skip("needs named pipes")
    a, b = twins
    os.mkfifo(a / "pipe")
    assert tool.main([str(a), str(b), str(tmp_path / "out"), "--fail-on-diff"]) == 2
    expected = f"error: cannot read {a / 'pipe'}: not a file, a folder or a link\n"
    assert capsys.readouterr().err == expected


@pytest.mark.parametrize("name", ["JSON_NAME", "MARKDOWN_NAME"])
def test_main_refuses_a_report_file_that_cannot_be_written(
    tool: ModuleType,
    twins: tuple[Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    report = tmp_path / "out" / getattr(tool, name)
    report.mkdir(parents=True)
    a, b = (str(p) for p in twins)
    assert tool.main([a, b, str(tmp_path / "out"), "--fail-on-diff"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith(f"error: cannot write {report}: ")
    assert "identical" not in captured.out
