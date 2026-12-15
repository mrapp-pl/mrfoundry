"""Compile the app's Qt translation sources (``.ts``) into the binaries Qt loads (``.qm``).

Only the ``.ts`` files are committed; the ``.qm`` files are build output (git-ignored). They
are compiled with ``pyside6-lrelease``:

* by the hatchling build hook of ``mrf-app`` (``packages/mrf-app/hatch_build.py``), so every
  ``uv sync`` and every wheel build leaves them next to their ``.ts`` sources,
* by CI and the Windows build before the tests and before PyInstaller, with::

      uv run python -m mrfoundry.app.translation_build

* on the fly by :func:`mrfoundry.app.languages.ensure_translation_binary` when the app (or a
  test) needs a ``.qm`` file that is missing or older than its ``.ts`` file.

This module uses only the standard library and imports nothing from ``mrfoundry``: the build
hook loads it by file path in the isolated build environment.
"""

import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Sequence
from pathlib import Path

TRANSLATIONS_DIR = Path(__file__).resolve().parent / "i18n"
"""Directory with the app's ``.ts`` sources and the ``.qm`` files built from them."""


def find_qt_tool(name: str) -> str | None:
    """Return the path of a PySide6 command-line tool such as ``pyside6-lrelease``.

    The copy next to the running interpreter (the one of the locked PySide6 in the virtual
    environment) wins over one on ``PATH``. ``None`` when the tool is not found.
    """
    for candidate_name in (name, f"{name}.exe"):
        candidate = Path(sys.executable).parent / candidate_name
        if candidate.exists():
            return str(candidate)
    return shutil.which(name)


def lrelease() -> str:
    """Return the path of ``pyside6-lrelease``.

    Raises:
        FileNotFoundError: the tool is not installed (it comes with PySide6).
    """
    found = find_qt_tool("pyside6-lrelease")
    if found is None:
        raise FileNotFoundError("pyside6-lrelease not found; run `uv sync` first")
    return found


def binary_path(source: Path) -> Path:
    """Return the path of the ``.qm`` file built from ``source`` (next to it)."""
    return source.with_suffix(".qm")


def is_stale(source: Path, binary: Path) -> bool:
    """Return whether ``binary`` is missing or older than its ``source``."""
    if not binary.exists():
        return True
    return binary.stat().st_mtime < source.stat().st_mtime


def compile_translation(source: Path, binary: Path | None = None) -> Path:
    """Compile ``source`` (``.ts``) into ``binary`` (``.qm``, next to it by default).

    The file is written under a temporary name and then moved into place, so a reader (or a
    second compiler running at the same time) never sees a half-written file. The temporary
    file is created like any new file (``open`` mode ``"x"``), so on POSIX the ``.qm`` gets
    ``0o666`` masked by the umask, not the ``0o600`` of :func:`tempfile.mkstemp`, and another
    account using the same checkout can still load it. (:mod:`mrfoundry.core.tempfiles` does
    the same, but this module must stay standard-library only.)

    Raises:
        FileNotFoundError: ``pyside6-lrelease`` is not installed.
        subprocess.CalledProcessError: ``pyside6-lrelease`` failed.
        OSError: the file cannot be written.
    """
    target = binary_path(source) if binary is None else binary
    tool = lrelease()
    temporary = target.parent / f".{target.stem}-{uuid.uuid4().hex}.qm"
    with open(temporary, "xb"):  # exclusive create, mode follows the umask
        pass
    try:
        subprocess.run([tool, str(source), "-qm", str(temporary)], check=True, capture_output=True)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def compile_directory(i18n_dir: Path = TRANSLATIONS_DIR, *, only_stale: bool = False) -> list[Path]:
    """Compile every ``.ts`` file of ``i18n_dir``; return the paths of the ``.qm`` files.

    With ``only_stale``, a ``.qm`` file newer than its ``.ts`` file is kept as it is (it is
    still returned).

    Raises:
        FileNotFoundError: ``i18n_dir`` has no ``.ts`` file, or ``pyside6-lrelease`` is
            missing.
    """
    sources = sorted(i18n_dir.glob("*.ts"))
    if not sources:
        raise FileNotFoundError(f"{i18n_dir}: no .ts files")
    built = []
    for source in sources:
        binary = binary_path(source)
        if not only_stale or is_stale(source, binary):
            compile_translation(source, binary)
        built.append(binary)
    return built


def main(argv: Sequence[str] | None = None) -> int:
    """Compile the ``.ts`` files of the given directories (default: the app's ``i18n``)."""
    args = sys.argv[1:] if argv is None else list(argv)
    dirs = [Path(arg) for arg in args] or [TRANSLATIONS_DIR]
    for directory in dirs:
        for binary in compile_directory(directory):
            print(f"built {binary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
