"""Build identity of the running code: the git commit it was built from and the app version.

Every ``mrf-*`` package reports version ``0.0.0``, so the package versions cannot tell two
builds apart. The commit can. It comes from one of three places, in this order:

1. **Build stamp.** ``installer/mrfoundry.spec`` writes :data:`BUILD_STAMP_FILE_NAME` at
   build time (:func:`write_build_stamp`) and puts it into the bundle next to this module.
   When the stamp exists it is the only source: a bundle has no ``.git``, and a bundle built
   inside a checkout must not report that checkout's commit.
2. **Git.** In a dev checkout (this module under ``packages/mrf-project/src`` of a git working
   tree) the commit is read with ``git rev-parse HEAD`` at run time. The working tree is
   "modified" when ``git status --porcelain --untracked-files=no`` lists a change to a tracked
   file; untracked files do not count.
3. **Unknown.** Otherwise, including a frozen bundle without a stamp, the commit is recorded
   as :data:`UNKNOWN`. It is never guessed.

The identity goes into ``Provenance.tool_versions`` under :data:`BUILD_COMMIT_KEY` and
:data:`APP_VERSION_KEY` (:func:`build_versions`). Both keys contain a space, so they can never
collide with a distribution name.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Final, Literal

__all__ = [
    "APP_DISTRIBUTION",
    "APP_VERSION_KEY",
    "BUILD_COMMIT_KEY",
    "BUILD_STAMP_FILE_NAME",
    "BUILD_STAMP_PATH",
    "UNKNOWN",
    "BuildIdentity",
    "app_version",
    "build_identity",
    "build_versions",
    "read_build_stamp",
    "read_git_identity",
    "write_build_stamp",
]

UNKNOWN: Final = "unknown"
"""Value recorded when the commit or the app version cannot be determined."""

BUILD_COMMIT_KEY: Final = "build commit"
"""Key of the build commit in ``Provenance.tool_versions``."""

APP_VERSION_KEY: Final = "app version"
"""Key of the app version (:data:`APP_DISTRIBUTION`) in ``Provenance.tool_versions``."""

APP_DISTRIBUTION: Final = "mrf-app"
"""Distribution whose installed version is the app version (as in the About dialog)."""

BUILD_STAMP_FILE_NAME: Final = "build_stamp.json"
"""File name of the build stamp; the bundle has it next to this module."""

BUILD_STAMP_PATH: Final = Path(__file__).resolve().with_name(BUILD_STAMP_FILE_NAME)
"""Where the running code looks for the build stamp."""

_COMMIT_RE: Final = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # SHA-1 or SHA-256 object names
_GIT_TIMEOUT_S: Final = 10.0
_CHECKOUT_PARENT_INDEX: Final = 5
"""This module is in ``packages/mrf-project/src/mrfoundry/project``; its fifth parent is the
root of the checkout."""
_GIT_REPOSITORY_ENV_VARS: Final = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)
"""Variables of the caller that :func:`_git` drops.

They point git at another repository, work tree, index or object store; git sets some of
them in hooks. This is the part of ``git rev-parse --local-env-vars`` that changes which
commit or status git reads; the config, graft and replace variables stay, so a caller's
``safe.directory`` given with ``-c`` still applies.
"""

Source = Literal["stamp", "git", "unknown"]


@dataclass(frozen=True)
class BuildIdentity:
    """The commit the running code was built from.

    Attributes:
        commit: Full hex object name of the commit, or ``None`` when unknown.
        modified: Whether tracked files differed from ``commit``; ``None`` when unknown.
        source: Where the commit came from.
    """

    commit: str | None
    modified: bool | None
    source: Source

    @property
    def label(self) -> str:
        """The commit as recorded: ``<commit>``, ``<commit> (modified)`` or ``unknown``."""
        if self.commit is None:
            return UNKNOWN
        if self.modified is None:
            return f"{self.commit} (modified state unknown)"
        return f"{self.commit} (modified)" if self.modified else self.commit


_UNKNOWN_IDENTITY: Final = BuildIdentity(commit=None, modified=None, source="unknown")


def build_identity(
    *, stamp_path: Path | None = None, checkout: Path | None = None
) -> BuildIdentity:
    """Return the build identity of the running code (see the module docstring).

    Args:
        stamp_path: Build stamp to read; defaults to :data:`BUILD_STAMP_PATH`.
        checkout: Git working tree to read when there is no stamp; defaults to the checkout
            this module lies in, if any. A frozen bundle never reads git.
    """
    stamp = BUILD_STAMP_PATH if stamp_path is None else stamp_path
    if stamp.is_file():
        return read_build_stamp(stamp)
    if getattr(sys, "frozen", False):
        return _UNKNOWN_IDENTITY
    root = _own_checkout() if checkout is None else checkout
    if root is None:
        return _UNKNOWN_IDENTITY
    return read_git_identity(root)


def app_version() -> str:
    """Installed version of :data:`APP_DISTRIBUTION`, or :data:`UNKNOWN`."""
    try:
        return metadata.version(APP_DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return UNKNOWN


def build_versions() -> dict[str, str]:
    """The build identity as entries of ``Provenance.tool_versions``."""
    return {BUILD_COMMIT_KEY: build_identity().label, APP_VERSION_KEY: app_version()}


def read_git_identity(root: Path) -> BuildIdentity:
    """Read the commit and the modified flag of the git working tree at ``root``."""
    head = _git(root, "rev-parse", "HEAD")
    commit = head.strip() if head is not None else ""
    if not _COMMIT_RE.fullmatch(commit):
        return _UNKNOWN_IDENTITY
    status = _git(root, "status", "--porcelain", "--untracked-files=no")
    modified = None if status is None else bool(status.strip())
    return BuildIdentity(commit=commit, modified=modified, source="git")


def read_build_stamp(path: Path) -> BuildIdentity:
    """Read a build stamp written by :func:`write_build_stamp`; a bad stamp gives unknown."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        # RecursionError: deeply nested arrays or objects.
        return _UNKNOWN_IDENTITY
    if not isinstance(document, dict):
        return _UNKNOWN_IDENTITY
    commit = document.get("commit")
    modified = document.get("modified")
    if not isinstance(commit, str) or not _COMMIT_RE.fullmatch(commit):
        return _UNKNOWN_IDENTITY
    if not isinstance(modified, bool):
        modified = None
    return BuildIdentity(commit=commit, modified=modified, source="stamp")


def write_build_stamp(path: Path, checkout: Path) -> BuildIdentity:
    """Write the build stamp of the git working tree ``checkout`` to ``path``; return it.

    An unknown commit is written as ``null``, so the bundle records it as unknown.
    """
    identity = read_git_identity(checkout)
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"commit": identity.commit, "modified": identity.modified}
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return identity


def _own_checkout() -> Path | None:
    """Root of the git checkout this module lies in, or ``None`` for an installed copy."""
    here = Path(__file__).resolve()
    parents = here.parents
    if len(parents) <= _CHECKOUT_PARENT_INDEX:
        return None
    root = parents[_CHECKOUT_PARENT_INDEX]
    if here.relative_to(root).parts[:3] != ("packages", "mrf-project", "src"):
        return None
    return root if (root / ".git").exists() else None


def _git(root: Path, *args: str) -> str | None:
    """Output of ``git -C root <args>``, or ``None`` when git is missing or fails."""
    # Git must find the repository from ``root`` alone, not from the caller's environment.
    env = {key: value for key, value in os.environ.items() if key not in _GIT_REPOSITORY_ENV_VARS}
    # No optional locks: a status must not take the index lock of a working tree in use.
    env["GIT_OPTIONAL_LOCKS"] = "0"
    # On Windows a GUI process started without a console would flash one for each git call.
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW
    try:
        # Bytes, not text: with ``core.quotePath=false`` git prints file names as they are,
        # which need not decode in the locale encoding or in UTF-8.
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            check=False,
            env=env,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    # The commit hash from rev-parse is ASCII; a status line whose file name does not decode
    # only has to stay non-empty.
    return completed.stdout.decode("utf-8", errors="replace")
