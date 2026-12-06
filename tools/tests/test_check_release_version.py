"""Tests for ``tools/check_release_version.py``."""

import importlib.util
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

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


@pytest.mark.parametrize("tag", ["0.1.0", "v0.1", "v0.1.0-rc1", "v1.0.0.1", "vx.y.z", "release"])
def test_malformed_tag_is_rejected(tag: str, tmp_path: Path) -> None:
    tool = _load_tool()
    assert tool.tag_version(tag) is None
    assert tool.main([tag, str(_pyproject(tmp_path, "0.1.0"))]) == 2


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
    assert tool.package_version(tool.APP_PYPROJECT) == data["project"]["version"]
