"""Build the raster files of the application icon from its SVG master artwork.

The master is ``packages/mrf-app/src/mrfoundry/app/resources/mrfoundry.svg``. This tool
renders it with QtSvg and writes, next to it:

* ``mrfoundry-<size>.png`` for every size in :data:`ICON_SIZES`: the window icon that the
  app loads at run time (:mod:`mrfoundry.app.app_icon`),
* ``mrfoundry.ico``: the same images in one Windows icon file, for ``mrfoundry.exe``,
  ``mrf.exe`` and the setup program (``installer/mrfoundry.spec``, ``installer/mrfoundry.iss``).

The outputs are committed, so the app runs from a checkout and the installer build needs no
icon step. Rebuild them after changing the SVG (from the repository root)::

    uv run python tools/build_app_icon.py

``--check`` only verifies that the committed files exist and hold the expected sizes; it
does not compare pixels, because QtSvg anti-aliasing may differ between platforms. Exit
code 0 when everything is in place, 1 otherwise.
"""

import argparse
import struct
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESOURCES_DIR = REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/resources"
SVG_NAME = "mrfoundry.svg"
ICO_NAME = "mrfoundry.ico"

ICON_SIZES: tuple[int, ...] = (16, 20, 24, 32, 40, 48, 64, 128, 256)
"""Pixel sizes of the icon images: the sizes Windows asks for at 100-200 % display scaling
(title bar, taskbar, Explorer views), plus 128 for high-DPI window icons."""

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_ICO_HEADER = struct.Struct("<HHH")  # reserved (0), type (1 = icon), image count
# Directory entry: width, height, colors, reserved, planes, bits per pixel, size, offset.
_ICO_ENTRY = struct.Struct("<BBBBHHII")


def png_name(size: int) -> str:
    """Return the file name of the PNG image of ``size`` pixels."""
    return f"mrfoundry-{size}.png"


def png_size(data: bytes) -> tuple[int, int]:
    """Return the (width, height) of a PNG image, read from its header chunk."""
    if not data.startswith(_PNG_SIGNATURE) or data[12:16] != b"IHDR":
        raise ValueError("not a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def ico_bytes(images: Sequence[bytes]) -> bytes:
    """Return a Windows ``.ico`` file holding the given square PNG images.

    PNG-compressed entries are valid in icon files since Windows Vista; each entry stores
    its size, with 0 meaning 256 pixels.
    """
    offset = _ICO_HEADER.size + _ICO_ENTRY.size * len(images)
    directory = [_ICO_HEADER.pack(0, 1, len(images))]
    for image in images:
        width, height = png_size(image)
        if width != height or not 1 <= width <= 256:
            raise ValueError(f"icon images must be square and at most 256 px, got {width}x{height}")
        side = width % 256  # 256 is stored as 0
        directory.append(_ICO_ENTRY.pack(side, side, 0, 0, 1, 32, len(image), offset))
        offset += len(image)
    return b"".join(directory) + b"".join(images)


def ico_sizes(data: bytes) -> list[int]:
    """Return the pixel size of each image in a ``.ico`` file, checking its PNG entries."""
    reserved, kind, count = _ICO_HEADER.unpack_from(data)
    if reserved != 0 or kind != 1:
        raise ValueError("not an icon file")
    sizes = []
    for index in range(count):
        width, height, _, _, _, _, length, offset = _ICO_ENTRY.unpack_from(
            data, _ICO_HEADER.size + index * _ICO_ENTRY.size
        )
        image = data[offset : offset + length]
        side = width or 256
        if len(image) != length or png_size(image) != (side, height or 256):
            raise ValueError(f"icon entry {index} does not match its directory entry")
        sizes.append(side)
    return sizes


def render_png(svg: Path, size: int) -> bytes:
    """Render ``svg`` into a square PNG image of ``size`` pixels with a transparent background."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
    from PySide6.QtGui import QImage, QImageWriter, QPainter
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(str(svg))
    if not renderer.isValid():
        raise ValueError(f"{svg}: not a valid SVG file")
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    # QImageWriter rather than QImage.save: PySide6 rejects the bytes format argument that
    # its type stubs require for QImage.save(QIODevice, format).
    writer = QImageWriter(buffer, QByteArray(b"png"))
    if not writer.write(image):
        raise RuntimeError(f"cannot encode the {size} px icon as PNG: {writer.errorString()}")
    buffer.close()
    return bytes(data.data())


def build(resources_dir: Path = RESOURCES_DIR) -> list[Path]:
    """Render the SVG in ``resources_dir`` into its PNG and ICO files; return the files written."""
    svg = resources_dir / SVG_NAME
    images = [render_png(svg, size) for size in ICON_SIZES]
    written = []
    for size, image in zip(ICON_SIZES, images, strict=True):
        target = resources_dir / png_name(size)
        target.write_bytes(image)
        written.append(target)
    ico = resources_dir / ICO_NAME
    ico.write_bytes(ico_bytes(images))
    written.append(ico)
    return written


def check(resources_dir: Path = RESOURCES_DIR) -> list[str]:
    """Return one message per problem with the icon files in ``resources_dir`` (empty if none)."""
    problems: list[str] = []
    if not (resources_dir / SVG_NAME).exists():
        problems.append(f"{resources_dir / SVG_NAME}: missing")
    for size in ICON_SIZES:
        path = resources_dir / png_name(size)
        if not path.exists():
            problems.append(f"{path}: missing (run tools/build_app_icon.py)")
            continue
        try:
            found = png_size(path.read_bytes())
        except ValueError as error:
            problems.append(f"{path}: {error}")
            continue
        if found != (size, size):
            problems.append(f"{path}: {found[0]}x{found[1]} px, expected {size}x{size}")
    ico = resources_dir / ICO_NAME
    if not ico.exists():
        problems.append(f"{ico}: missing (run tools/build_app_icon.py)")
    else:
        try:
            sizes = ico_sizes(ico.read_bytes())
        except (ValueError, struct.error) as error:
            problems.append(f"{ico}: {error}")
        else:
            if sorted(sizes) != sorted(ICON_SIZES):
                problems.append(f"{ico}: sizes {sizes}, expected {list(ICON_SIZES)}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """Build (or, with ``--check``, verify) the icon files; return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--check", action="store_true", help="only verify the committed files, write nothing"
    )
    parser.add_argument(
        "--resources", type=Path, default=RESOURCES_DIR, help="folder of the SVG and its outputs"
    )
    args = parser.parse_args(argv)
    if not args.check:
        for path in build(args.resources):
            print(f"wrote {path}")
    problems = check(args.resources)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
