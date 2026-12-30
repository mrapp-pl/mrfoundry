"""The user guide says in one place how to call ``mrf`` in PowerShell after the installation.

The folders come from ``installer/mrfoundry.iss``. The lines are compared with the script as text;
nothing here runs PowerShell or the installer.
"""

import re
from pathlib import Path

import pytest

from mrfoundry.app.help_viewer import heading_slug, markdown_links

REPO = Path(__file__).resolve().parents[3]
GUIDE = REPO / "docs" / "user"
HOME = "getting-started.md"
HEADING = "Call mrf in PowerShell on Windows"
EXAMPLE = "solidification-example.md"
"""The worked example repeats the line for one user, because it has to be complete."""


def _text(page: str) -> str:
    return (GUIDE / page).read_text("utf-8")


def _section() -> str:
    (section,) = re.findall(rf"^### {HEADING}\n(.*?)(?=^#|\Z)", _text(HOME), re.M | re.S)
    return str(section)


def _alias_lines(text: str) -> list[str]:
    return re.findall(r"^\s*(Set-Alias .*)$", text, re.M)


def test_the_lines_name_the_folders_of_the_installer() -> None:
    script = (REPO / "installer" / "mrfoundry.iss").read_text("utf-8")
    lines = script.splitlines()
    (name,) = re.findall(r'^#define AppName "(.*)"$', script, re.M)
    # {autopf} is the program folder of the user, or that of the computer for all users.
    assert r"DefaultDirName={autopf}\{#AppName}" in lines
    assert "PrivilegesRequired=lowest" in lines
    assert "PrivilegesRequiredOverridesAllowed=dialog" in lines  # setup offers "all users"
    # Without this line, "all users" would mean "Program Files (x86)".
    assert "ArchitecturesInstallIn64BitMode=x64compatible" in lines

    one_user, all_users = re.split(
        r"^After an installation for all users:$", _section(), flags=re.M
    )
    assert "After an installation for you only:" in one_user
    assert _alias_lines(one_user) == [rf'Set-Alias mrf "$env:LOCALAPPDATA\Programs\{name}\mrf.exe"']
    assert _alias_lines(all_users) == [rf'Set-Alias mrf "$env:ProgramFiles\{name}\mrf.exe"']


def test_no_other_page_repeats_the_lines() -> None:
    pages = {path.name: _alias_lines(path.read_text("utf-8")) for path in GUIDE.glob("*.md")}
    first, _ = pages.pop(HOME)
    assert {page: lines for page, lines in pages.items() if lines} == {EXAMPLE: [first]}


@pytest.mark.parametrize(
    "page",
    ["computer-resources.md", "gating.md", "solidification.md", EXAMPLE, "troubleshooting.md"],
)
def test_the_other_pages_link_to_the_section(page: str) -> None:
    assert f"{HOME}#{heading_slug(HEADING)}" in markdown_links(_text(page))


@pytest.mark.parametrize("start", ["1. Install and start", "8. Export the casting as a STEP file"])
def test_the_page_itself_links_to_the_section(start: str) -> None:
    (part,) = re.findall(rf"^## {re.escape(start)}\n(.*?)(?=^## )", _text(HOME), re.M | re.S)
    assert f"#{heading_slug(HEADING)}" in markdown_links(part)
