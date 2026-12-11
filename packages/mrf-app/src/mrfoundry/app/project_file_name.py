"""The file name suffix of a project and the rule that adds it (no Qt, used by the CLI too)."""

from pathlib import Path
from typing import Final

PROJECT_SUFFIX: Final = ".mrcast"
"""File name suffix of a project."""


def project_output_path(target: Path) -> Path:
    """Return ``target`` with ``.mrcast`` added unless it already has that suffix.

    The suffix is compared without regard to case. Another suffix is kept and ``.mrcast`` is
    added after it (``project.zip`` becomes ``project.zip.mrcast``). The desktop app's New
    project and Save as dialogs and ``mrf import -o`` all use this rule.
    """
    if target.suffix.lower() == PROJECT_SUFFIX:
        return target
    return target.with_name(target.name + PROJECT_SUFFIX)
