r"""Locate the third-party license notices that the installed app ships.

The Windows bundle has ``licenses\THIRD-PARTY-NOTICES.txt`` next to the executable (the
spec generates it with ``tools/third_party_licenses.py``, the installer copies it to
``{app}\licenses\``). A development checkout has no such file.
"""

import sys
from pathlib import Path
from typing import Final

from mrfoundry.app.path_checks import path_is_file

NOTICES_FOLDER: Final = "licenses"
NOTICES_NAME: Final = "THIRD-PARTY-NOTICES.txt"


def notices_file() -> Path | None:
    """Return the notices file of the bundle, or ``None`` when there is none.

    Only a frozen (bundled) app looks for it, next to its executable; a run from a source
    checkout has no bundle and returns ``None``. Raises ``OSError`` when the system cannot
    tell whether the file is there (for example no access to the folder).
    """
    if not getattr(sys, "frozen", False):
        return None
    path = Path(sys.executable).resolve().parent / NOTICES_FOLDER / NOTICES_NAME
    return path if path_is_file(path) else None
