"""The uninstall cleanup entries of ``installer/mrfoundry.iss`` (no Windows needed).

The names come from the app code; CI removes them for real in the "[installer checks]" steps.
"""

import re
from pathlib import Path

ISS = Path(__file__).resolve().parents[2] / "installer" / "mrfoundry.iss"
ORGANIZATION = "mrapp"
APPLICATION = "mrFOUNDRY Cast Design"


def _section_lines(name: str) -> list[str]:
    """Return the non-comment, non-empty lines of the ``[name]`` section."""
    lines: list[str] = []
    in_section = False
    for raw in ISS.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if stripped.startswith("["):
            in_section = stripped.lower() == f"[{name.lower()}]"
        elif in_section and stripped and not stripped.startswith(";"):
            lines.append(stripped)
    return lines


def test_names_match_the_app_code() -> None:
    main = ISS.parents[1] / "packages/mrf-app/src/mrfoundry/app"
    assert f'ORGANIZATION_NAME = "{ORGANIZATION}"' in (main / "main.py").read_text(encoding="utf-8")
    assert f'APP_NAME = "{APPLICATION}"' in (main / "main_window.py").read_text(encoding="utf-8")


def test_uninstall_delete_removes_only_the_application_folder() -> None:
    entries = _section_lines("UninstallDelete")
    assert entries == [
        f'Type: filesandordirs; Name: "{{localappdata}}\\{ORGANIZATION}\\{APPLICATION}"'
    ]


def test_registry_deletes_only_the_application_settings_key() -> None:
    deleted = [
        line
        for line in _section_lines("Registry")
        if re.search(r"Flags:.*\buninsdeletekey\b", line) and "HKCU" in line.split(";")[0]
    ]
    assert deleted == [
        f'Root: HKCU; Subkey: "Software\\{ORGANIZATION}\\{APPLICATION}"; '
        "ValueType: none; Flags: uninsdeletekey"
    ]


def test_no_entry_deletes_the_shared_parent_or_user_documents() -> None:
    for line in _section_lines("UninstallDelete") + _section_lines("Registry"):
        assert not re.search(r'(Name|Subkey): "(\{localappdata\}\\mrapp|Software\\mrapp)"', line)
        assert "{userdocs}" not in line
        assert "{commondocs}" not in line
