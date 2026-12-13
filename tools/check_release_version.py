"""Check that a release tag (``vX.Y.Z``) matches the version the build stamps on the app.

The Windows build takes the app version from the installed metadata of ``mrf-app``
(``importlib.metadata``), which is the ``version`` of ``packages/mrf-app/pyproject.toml``.
The About dialog shows it and ``build-windows.yml`` passes it to Inno Setup as
``/DAppVersion``, so it is also the version of the installer and of its file name. The
release workflow names the onedir zip after the tag. Pushing a tag whose version differs
from the package version would give files that disagree with each other, so the release
workflow runs this check first and fails with a message that says what to change.

Usage (from the repository root, no dependencies, Python 3.11 or newer)::

    python tools/check_release_version.py v0.1.0 [PYPROJECT]

Exit code 0 when the tag version equals the version in ``PYPROJECT`` (default
``packages/mrf-app/pyproject.toml``), 1 otherwise, 2 for a malformed tag name. A
``PYPROJECT`` that cannot be read, is not valid TOML, or has no static ``[project] version``
gives one ``error: <path>: ...`` line and exit code 1.
"""

import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_PYPROJECT = REPO_ROOT / "packages/mrf-app/pyproject.toml"
# Canonical X.Y.Z: ASCII digits only, no leading zeros (hatchling would normalize 01.2.0 to
# 1.2.0, so the installer would show a version that differs from the raw text).
_PART = r"(?:0|[1-9][0-9]*)"
VERSION_PATTERN = re.compile(rf"{_PART}\.{_PART}\.{_PART}")
TAG_PATTERN = re.compile(rf"v({_PART}\.{_PART}\.{_PART})")


def tag_version(tag: str) -> str | None:
    """Return ``X.Y.Z`` for a tag ``vX.Y.Z`` (``refs/tags/`` prefix allowed), else ``None``."""
    match = TAG_PATTERN.fullmatch(tag.removeprefix("refs/tags/"))
    return match.group(1) if match else None


class PyprojectError(ValueError):
    """``pyproject`` cannot be read, is not valid TOML, or has no static version."""


def _display(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def package_version(pyproject: Path) -> str:
    """Return the ``[project] version`` of ``pyproject``.

    Raises ``PyprojectError`` with a ``<path>: ...`` message when the file cannot be read,
    is not valid UTF-8 TOML, or has no static ``[project] version``.
    """
    where = _display(pyproject)
    try:
        with pyproject.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError as error:
        reason = error.strerror or type(error).__name__
        raise PyprojectError(f"{where}: cannot read the file ({reason})") from error
    except UnicodeDecodeError as error:
        raise PyprojectError(f"{where}: not valid TOML (not UTF-8: {error.reason})") from error
    except tomllib.TOMLDecodeError as error:
        raise PyprojectError(f"{where}: not valid TOML ({error})") from error
    project = data.get("project")
    version = project.get("version") if isinstance(project, dict) else None
    if not isinstance(version, str):
        raise PyprojectError(
            f"{where}: no static [project] version (the build reads the app version from it)"
        )
    return version


def check(tag: str, pyproject: Path = APP_PYPROJECT) -> list[str]:
    """Return one message per problem (empty when the tag matches the package version)."""
    expected = tag_version(tag)
    if expected is None:
        return [
            f"tag '{tag}' is not of the form vX.Y.Z (digits only, no leading zeros, "
            f"for example v0.1.0)"
        ]
    try:
        actual = package_version(pyproject)
    except PyprojectError as error:
        return [str(error)]
    if VERSION_PATTERN.fullmatch(actual) is None:
        return [
            f"the version '{actual}' in {_display(pyproject)} is not a canonical X.Y.Z (digits "
            f"only, no leading zeros, for example 0.1.0); the build would stamp a normalized "
            f"version on the app and the installer. Fix it in a pull request."
        ]
    if actual != expected:
        return [
            f"tag '{tag}' wants version {expected}, but the build stamps {actual} on the "
            f"app and the installer (the version in {_display(pyproject)}). Set that version to "
            f"{expected} in a pull request, merge it, and push the tag on the merge commit "
            f"(or fix the tag)."
        ]
    return []


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 2:
        print(__doc__, file=sys.stderr)
        return 2
    pyproject = Path(argv[1]) if len(argv) == 2 else APP_PYPROJECT
    if tag_version(argv[0]) is None:
        print(f"error: {check(argv[0], pyproject)[0]}", file=sys.stderr)
        return 2
    problems = check(argv[0], pyproject)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if not problems:
        print(f"OK: tag {argv[0]} matches the app version {package_version(pyproject)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
