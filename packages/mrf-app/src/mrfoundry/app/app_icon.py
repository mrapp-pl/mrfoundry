"""Application icon.

The icon images live in the ``resources`` directory next to this module: ``mrfoundry.svg``
is the master artwork, and ``mrfoundry-<size>.png`` and ``mrfoundry.ico`` are built from it
by ``tools/build_app_icon.py`` (committed, so the app runs straight from a checkout). The
window icon uses the PNG files; the ``.ico`` file goes into the Windows executables and the
setup program.
"""

from pathlib import Path

from PySide6.QtGui import QIcon

RESOURCES_DIR = Path(__file__).resolve().parent / "resources"
"""Directory with the icon files."""

ICON_SIZES: tuple[int, ...] = (16, 20, 24, 32, 40, 48, 64, 128, 256)
"""Pixel sizes of the PNG icon images (the same list as in ``tools/build_app_icon.py``)."""


def icon_image(size: int) -> Path:
    """Return the path of the PNG icon image of ``size`` pixels."""
    return RESOURCES_DIR / f"mrfoundry-{size}.png"


def app_icon() -> QIcon:
    """Return the application icon with every PNG size that is present.

    Needs a running ``QGuiApplication``. A missing file is skipped, so the icon is null only
    when no image is found (the smoke test checks for that in the installed app).
    """
    icon = QIcon()
    for size in ICON_SIZES:
        path = icon_image(size)
        if path.exists():
            icon.addFile(str(path))
    return icon
