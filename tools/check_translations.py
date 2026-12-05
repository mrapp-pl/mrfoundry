"""Check that every committed ``.qm`` file is exactly what ``pyside6-lrelease`` builds.

The compiled Qt translation files of the app (``.qm``) are committed next to their ``.ts``
sources, so the app runs from a checkout and the installer bundles them as they are. This
check, run in CI, recompiles every ``.ts`` file and fails when a committed ``.qm`` file
differs byte for byte, is missing, or has no ``.ts`` source.

Usage (from the repository root)::

    uv run python tools/check_translations.py [I18N_DIR ...]

Without arguments it checks ``packages/mrf-app/src/mrfoundry/app/i18n``. Exit code 0 when
everything matches, 1 otherwise. ``pyside6-lrelease`` output is deterministic for a given
PySide6 version (the one pinned in ``uv.lock``).
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_I18N_DIRS = (REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/i18n",)


def _lrelease() -> str:
    """Return the path of ``pyside6-lrelease`` (next to the running Python, or on PATH)."""
    for name in ("pyside6-lrelease", "pyside6-lrelease.exe"):
        candidate = Path(sys.executable).parent / name
        if candidate.exists():
            return str(candidate)
    found = shutil.which("pyside6-lrelease")
    if found is None:
        raise FileNotFoundError("pyside6-lrelease not found; run `uv sync` first")
    return found


def check_directory(i18n_dir: Path) -> list[str]:
    """Return one message per problem found in ``i18n_dir`` (empty when all is in sync)."""
    problems: list[str] = []
    sources = sorted(i18n_dir.glob("*.ts"))
    if not sources:
        problems.append(f"{i18n_dir}: no .ts files")
    lrelease = _lrelease()
    with tempfile.TemporaryDirectory() as tmp:
        for source in sources:
            committed = source.with_suffix(".qm")
            built = Path(tmp) / committed.name
            subprocess.run(
                [lrelease, str(source), "-qm", str(built)], check=True, capture_output=True
            )
            if not committed.exists():
                problems.append(f"{committed}: missing (build it from {source.name})")
            elif committed.read_bytes() != built.read_bytes():
                problems.append(
                    f"{committed}: differs from pyside6-lrelease output of {source.name}"
                )
    for compiled in sorted(i18n_dir.glob("*.qm")):
        if not compiled.with_suffix(".ts").exists():
            problems.append(f"{compiled}: no .ts source")
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dirs = [Path(arg) for arg in args] or list(DEFAULT_I18N_DIRS)
    problems = [problem for directory in dirs for problem in check_directory(directory)]
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        print(
            "Rebuild the .qm files with pyside6-lrelease (see mrfoundry.app.languages).",
            file=sys.stderr,
        )
        return 1
    print(f"OK: the .qm files in {len(dirs)} directory(ies) match their .ts sources")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
