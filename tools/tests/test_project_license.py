"""The license of mrFOUNDRY (ADR 0002) is the same in the root, the packages and the README."""

import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECTS = [REPO_ROOT, *sorted(p.parent for p in REPO_ROOT.glob("packages/*/pyproject.toml"))]


def test_every_package_is_covered() -> None:
    assert len(PROJECTS) > 1


@pytest.mark.parametrize("project", PROJECTS, ids=lambda p: p.name)
def test_the_project_declares_and_ships_the_license(project: Path) -> None:
    metadata = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert metadata["license"] == "PolyForm-Noncommercial-1.0.0"
    assert metadata["license-files"] == ["LICENSE"]
    assert (project / "LICENSE").read_bytes() == (REPO_ROOT / "LICENSE").read_bytes()


def test_the_license_starts_with_the_required_notice() -> None:
    lines = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("Required Notice: Copyright (c) 2026 ")
    assert lines[2] == "# PolyForm Noncommercial License 1.0.0"


def test_the_readme_calls_the_license_source_available() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE)" in readme
    assert "open source" not in readme.lower()
