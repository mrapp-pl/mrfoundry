"""Tests for ``tools/notices_native.py`` (libraries compiled into the mrf-native module)."""

import hashlib
import importlib.util
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
NATIVE = ROOT / "packages" / "mrf-native"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def native() -> ModuleType:
    return _load("notices_native")


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load("third_party_licenses")


def test_nanobind_version_is_the_pin_of_the_build(native: ModuleType) -> None:
    """After a bump of the pin, check the license files of the new tag and update the module."""
    pyproject = tomllib.loads((NATIVE / "pyproject.toml").read_text(encoding="utf-8"))
    assert f"nanobind=={native.NANOBIND_VERSION}" in pyproject["build-system"]["requires"]


def test_versions_are_the_ones_the_package_readme_checked(native: ModuleType) -> None:
    readme = (NATIVE / "README.md").read_text(encoding="utf-8")
    for component in native.COMPONENTS:
        assert component.license_url in readme
        assert re.search(
            rf"^\| .*{component.name}.*\| {re.escape(component.version)} ", readme, re.MULTILINE
        )


def test_license_texts_are_the_upstream_bytes(native: ModuleType) -> None:
    for component in native.COMPONENTS:
        digest = hashlib.sha256(component.license_text.encode("utf-8")).hexdigest()
        assert digest == component.license_sha256, component.name


def test_runtime_notices_include_them_only_on_windows(
    native: ModuleType, tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n", encoding="utf-8")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    names = [c.name for c in native.COMPONENTS]
    assert names == ["nanobind", "robin-map"]
    assert [n.name for n in on_windows if n.name in names] == names
    assert not [n for n in elsewhere if n.name in names]


def test_rendered_entries_have_the_texts_and_every_copyright_line(
    native: ModuleType, tool: ModuleType
) -> None:
    text = tool.render_notices(native.native_notices(tool))
    for component in native.COMPONENTS:
        assert f"\n{component.name} {component.version}\n" in text
        assert component.license_text.rstrip() in text
    assert "Copyright (c) 2022 Wenzel Jakob" in text
    assert "Copyright (c) 2017 Thibaut Goetghebuer-Planchon" in text
    assert "Copyright (c) 2023 Hudson River Trading LLC" in text
    assert "Austin Appleby, in the public domain" in text


@pytest.mark.parametrize(
    ("path", "matches"),
    [
        ("_internal/mrfoundry/native/_native.cp313-win_amd64.pyd", True),
        ("_internal/mrfoundry/native/_native.cpython-313-x86_64-linux-gnu.so", True),
        ("_internal/mrfoundry/native/_native.pyi", False),
        ("_internal/mrfoundry/native/sub/_native.pyd", False),
    ],
)
def test_module_path(native: ModuleType, path: str, matches: bool) -> None:
    assert bool(native.MODULE_PATH.fullmatch(path)) is matches
