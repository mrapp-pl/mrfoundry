"""The file name of a project: the suffix ``.mrcast`` and adding it to a chosen name.

Kept free of Qt so that the command line (``mrf import``) and the desktop app (Save as, New
project) share one rule without the command line loading PySide6.
"""

from pathlib import Path
from typing import Final

PROJECT_SUFFIX: Final = ".mrcast"
"""File name suffix of a project."""


def project_output_path(target: Path) -> Path:
    """Return ``target`` with ``.mrcast`` added unless it already has that suffix.

    The suffix is compared without regard to case, so ``block.MRCAST`` is kept as it is. A
    name with another suffix keeps it and gets ``.mrcast`` added: ``block.zip`` becomes
    ``block.zip.mrcast``.
    """
    if target.suffix.lower() == PROJECT_SUFFIX:
        return target
    return target.with_name(target.name + PROJECT_SUFFIX)
