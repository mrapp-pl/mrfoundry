"""Tests for ``tools/check_release_version.py``."""

import importlib.util
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

# Non-ASCII digits (built with chr so linters do not flag the source).
ARABIC_ZERO = chr(0x660)
ARABIC_ONE = chr(0x661)
ARABIC_THREE = chr(0x663)

TOOL = Path(__file__).resolve().parents[1] / "check_release_version.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_release_version", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pyproject(tmp_path: Path, version: str) -> Path:
    path = tmp_path / "pyproject.toml"
    path.write_text(f'[project]\nname = "mrf-app"\nversion = "{version}"\n', encoding="utf-8")
    return path


def test_matching_tag_passes(tmp_path: Path) -> None:
    tool = _load_tool()
    assert tool.check("v0.1.0", _pyproject(tmp_path, "0.1.0")) == []
    assert tool.main(["v0.1.0", str(_pyproject(tmp_path, "0.1.0"))]) == 0


def test_ref_with_prefix_is_accepted(tmp_path: Path) -> None:
    tool = _load_tool()
    assert tool.check("refs/tags/v1.2.3", _pyproject(tmp_path, "1.2.3")) == []


def test_mismatch_fails_with_clear_message(tmp_path: Path) -> None:
    tool = _load_tool()
    problems = tool.check("v0.1.0", _pyproject(tmp_path, "0.0.0"))
    assert len(problems) == 1
    assert "wants version 0.1.0" in problems[0]
    assert "stamps 0.0.0" in problems[0]
    assert tool.main(["v0.1.0", str(_pyproject(tmp_path, "0.0.0"))]) == 1


@pytest.mark.parametrize(
    "tag",
    [
        "0.1.0",
        "v0.1",
        "v0.1.0-rc1",
        "v1.0.0.1",
        "vx.y.z",
        "release",
        "v01.2.0",
        "v1.02.0",
        "v1.2.00",
        f"v{ARABIC_ZERO}.{ARABIC_ZERO}.{ARABIC_ZERO}",
        f"v1.2.{ARABIC_THREE}",
    ],
)
def test_malformed_tag_is_rejected(tag: str, tmp_path: Path) -> None:
    tool = _load_tool()
    assert tool.tag_version(tag) is None
    assert tool.main([tag, str(_pyproject(tmp_path, "0.1.0"))]) == 2


@pytest.mark.parametrize("tag", ["v0.0.0", "v10.20.30"])
def test_zero_and_multi_digit_parts_are_valid(tag: str) -> None:
    assert _load_tool().tag_version(tag) == tag[1:]


@pytest.mark.parametrize(
    "version", ["01.2.0", "1.02.0", "1.2.00", "1.2", "1.2.0rc1", f"{ARABIC_ONE}.2.0"]
)
def test_non_canonical_package_version_fails(version: str, tmp_path: Path) -> None:
    """Hatchling would normalize these, so the raw text must not be accepted for any tag."""
    tool = _load_tool()
    problems = tool.check("v1.2.0", _pyproject(tmp_path, version))
    assert len(problems) == 1
    assert "not a canonical X.Y.Z" in problems[0]
    assert tool.main(["v1.2.0", str(_pyproject(tmp_path, version))]) == 1


def test_missing_version_is_an_error(tmp_path: Path) -> None:
    tool = _load_tool()
    path = tmp_path / "pyproject.toml"
    path.write_text('[project]\nname = "x"\ndynamic = ["version"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="no static"):
        tool.package_version(path)


def test_default_file_is_the_app_package_the_build_reads() -> None:
    """The tool must read the file whose version ends up in the metadata the build uses."""
    tool = _load_tool()
    data = tomllib.loads(tool.APP_PYPROJECT.read_text(encoding="utf-8"))
    assert data["project"]["name"] == "mrf-app"
    assert tool.VERSION_PATTERN.fullmatch(tool.package_version(tool.APP_PYPROJECT))


def _bad_pyprojects(tmp_path: Path) -> dict[str, tuple[Path, str]]:
    """Name -> (path, text expected after ``<path>: `` in the error line)."""
    invalid = tmp_path / "invalid.toml"
    invalid.write_text("[project\n", encoding="utf-8")
    not_utf8 = tmp_path / "not_utf8.toml"
    not_utf8.write_bytes(b'[project]\nversion = "\xff"\n')
    no_version = tmp_path / "no_version.toml"
    no_version.write_text('[project]\nname = "x"\ndynamic = ["version"]\n', encoding="utf-8")
    not_a_table = tmp_path / "not_a_table.toml"
    not_a_table.write_text('project = "x"\n', encoding="utf-8")
    not_a_string = tmp_path / "not_a_string.toml"
    not_a_string.write_text("[project]\nversion = 1\n", encoding="utf-8")
    directory = tmp_path / "directory.toml"
    directory.mkdir()
    return {
        "missing": (tmp_path / "nope.toml", "cannot read the file"),
        "directory": (directory, "cannot read the file"),
        "invalid": (invalid, "not valid TOML"),
        "not_utf8": (not_utf8, "not valid TOML"),
        "no_version": (no_version, "no static [project] version"),
        "not_a_table": (not_a_table, "no static [project] version"),
        "not_a_string": (not_a_string, "no static [project] version"),
    }


@pytest.mark.parametrize(
    "case",
    ["missing", "directory", "invalid", "not_utf8", "no_version", "not_a_table", "not_a_string"],
)
def test_unusable_pyproject_prints_one_error_line(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    path, reason = _bad_pyprojects(tmp_path)[case]
    assert tool.main(["v0.1.0", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"error: {tool._display(path)}: {reason}")


def test_unusable_pyproject_is_reported_by_check(tmp_path: Path) -> None:
    tool = _load_tool()
    path, _ = _bad_pyprojects(tmp_path)["missing"]
    assert tool.check("v0.1.0", path) == [
        f"{tool._display(path)}: cannot read the file (No such file or directory)"
    ]


def test_missing_pyproject_from_the_command_line_has_no_traceback(tmp_path: Path) -> None:
    missing = tmp_path / "nope.toml"
    result = subprocess.run(
        [sys.executable, str(TOOL), "v0.1.0", str(missing)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        f"error: {_load_tool()._display(missing)}: cannot read the file (No such file or directory)"
    ]
