"""The app's bundle holds h5py, which ``mrf solidify`` writes its results file with (issue #2834).

h5py is an extra of ``mrf-solid``. The installer is built from ``uv sync --all-packages --no-dev
--group installer``, without extras, so ``mrf-app`` has to require ``mrf-solid[results]``. These
tests follow ``uv.lock`` as that command does.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def installed(extras: tuple[tuple[str, str], ...] = (), groups: tuple[str, ...] = ()) -> set[str]:
    """Names of all packages for the workspace members with these extras and root groups."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages: dict[str, list[dict[str, Any]]] = {}
    for package in lock["package"]:
        packages.setdefault(package["name"], []).append(package)
    found: set[tuple[str, str]] = set()
    waiting = [(name, "") for name in lock["manifest"]["members"]] + list(extras)
    for group in groups:
        (root,) = packages["mrfoundry-workspace"]
        for needed in root["dev-dependencies"][group]:
            waiting += [(needed["name"], extra) for extra in ("", *needed.get("extra", ()))]
    while waiting:
        name, extra = waiting.pop()
        if (name, extra) in found:
            continue
        found.add((name, extra))
        for package in packages[name]:
            table = package.get("optional-dependencies", {}).get(extra, ()) if extra else ()
            for needed in table if extra else package.get("dependencies", ()):
                waiting += [(needed["name"], more) for more in ("", *needed.get("extra", ()))]
    return {name for name, _ in found}


def test_the_installer_has_h5py() -> None:
    names = installed(groups=("installer",))
    assert {"mrf-solid", "mrf-workflow", "numpy", "pyinstaller"} <= names
    assert "h5py" in names


def test_the_extra_and_the_dev_group_have_it() -> None:
    assert "h5py" in installed(extras=(("mrf-solid", "results"),))
    assert "h5py" in installed(groups=("dev",))


@pytest.mark.parametrize("workflow", ["build-windows.yml", "build-reproducibility.yml"])
def test_the_bundle_is_built_without_the_dev_group_and_extras(workflow: str) -> None:
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    commands = [line for line in text.splitlines() if "run: uv sync" in line]
    assert commands
    assert all("--no-dev" in line and "extra" not in line for line in commands)
