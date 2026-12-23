"""The file name suffix of a project and the rule that adds it (no Qt, used by the CLI too)."""

from pathlib import Path
from typing import Final

from mrfoundry.app.file_suffix import file_suffix

PROJECT_SUFFIX: Final = ".mrcast"
"""File name suffix of a project."""


def project_output_path(target: Path) -> Path:
    """Return ``target`` with ``.mrcast`` added unless it already has that suffix.

    The suffix is compared without regard to case. Another suffix is kept and ``.mrcast`` is
    added after it (``project.zip`` becomes ``project.zip.mrcast``). A name that is just the
    suffix (``.mrcast``, in any case, also in a folder) is kept as it is, although
    :func:`~mrfoundry.app.file_suffix.file_suffix` of such a dot-file name is empty. The
    desktop app's New project and Save as dialogs and ``mrf import -o`` all use this rule.
    """
    if file_suffix(target).lower() == PROJECT_SUFFIX or target.name.lower() == PROJECT_SUFFIX:
        return target
    return target.with_name(target.name + PROJECT_SUFFIX)
