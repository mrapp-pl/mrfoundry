"""The license table of the build tools in ``README.md`` names the versions pinned for the build.

The table states which license each build tool has at the pinned version and links to the
license file of that tag. A bump of a pin in ``[build-system] requires`` does not touch the
README, so the table once kept an old version (#2742). This test compares the two. When it
fails, read the license at the new tag before you change the row.
"""

import re
import tomllib
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).parents[1]
HEADING = "## Licenses of the build tools"

_EXACT_PIN = re.compile(r"(?P<name>[A-Za-z0-9._-]+)==(?P<version>[A-Za-z0-9.]+)")
_LINK_TAG = re.compile(r"/blob/v?(?P<tag>[^/]+)/")


def license_rows(readme: str) -> dict[str, tuple[str, str]]:
    """Return the version and the license file cell of each tool in the table under ``HEADING``."""
    rows = {}
    for line in readme.split(f"{HEADING}\n", 1)[1].split("\n#", 1)[0].splitlines():
        if line.startswith("|"):
            tool, version, _license, license_file, *_ = (
                cell.strip() for cell in line.strip("|").split("|")
            )
            rows[tool] = (version, license_file)
    return rows


def table_problems(requires: list[str], readme: str) -> list[str]:
    """Return one message for each build requirement that the table does not match."""
    rows = license_rows(readme)
    problems = []
    for requirement in requires:
        pin = _EXACT_PIN.fullmatch(requirement)
        if pin is None:
            problems.append(f"{requirement} is not an exact pin")
            continue
        name, pinned = pin.group("name", "version")
        if name not in rows:
            problems.append(f"{name} is not in the table")
            continue
        version, license_file = rows[name]
        if version != pinned:
            problems.append(f"{name} is pinned to {pinned} but the table has {version}")
        link = _LINK_TAG.search(license_file)
        tag = link.group("tag") if link else None
        if tag != pinned:
            problems.append(f"{name} is pinned to {pinned} but the license link has {tag}")
    return problems


@pytest.fixture(scope="module")
def requires() -> list[str]:
    pyproject = tomllib.loads((PACKAGE_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    pins: list[str] = pyproject["build-system"]["requires"]
    return pins


@pytest.fixture(scope="module")
def readme() -> str:
    return (PACKAGE_DIR / "README.md").read_text(encoding="utf-8")


def test_the_table_has_the_pinned_versions(requires: list[str], readme: str) -> None:
    assert requires
    assert table_problems(requires, readme) == []


def test_a_bumped_pin_is_caught(requires: list[str], readme: str) -> None:
    for requirement in requires:
        name, version = requirement.split("==")
        assert table_problems([f"{name}=={version}.1"], readme) == [
            f"{name} is pinned to {version}.1 but the table has {version}",
            f"{name} is pinned to {version}.1 but the license link has {version}",
        ]


def test_a_link_to_another_tag_is_caught() -> None:
    row = "| tool | 1.2.0 | MIT | [`LICENSE`](https://example.com/tool/blob/v1.1.2/LICENSE) | No |"
    assert table_problems(["tool==1.2.0"], f"{HEADING}\n\n{row}\n") == [
        "tool is pinned to 1.2.0 but the license link has 1.1.2"
    ]


def test_a_tool_without_a_row_and_a_loose_pin_are_caught(readme: str) -> None:
    assert table_problems(["new-tool==1.0", "nanobind>=3"], readme) == [
        "new-tool is not in the table",
        "nanobind>=3 is not an exact pin",
    ]
