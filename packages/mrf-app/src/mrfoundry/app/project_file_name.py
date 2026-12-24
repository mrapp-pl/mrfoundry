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


def writes_to_project_name(output: Path) -> bool:
    """Whether a file written to ``output`` would get the name of a project (``.mrcast``).

    The suffix is compared without regard to case. A symbolic link counts when its target or any
    link on the way to it has such a name: the exports write to the target, and a project may be
    a link itself. Dots and spaces at the end of the name are ignored: Windows removes them, so
    ``part.mrcast.`` is the file ``part.mrcast`` there.
    """
    return any(
        path.name.rstrip(". ").lower().endswith(PROJECT_SUFFIX)
        # The resolved path too: on Windows it has the long form of a short name (PART~1.MRC).
        for path in (*_link_chain(output), output.resolve())
    )


def _link_chain(path: Path) -> list[Path]:
    """``path`` and, when it is a symbolic link, every path it leads to, one link at a time.

    The chain ends at a path that is not a link (it need not exist), at a link that cannot be
    read, or where a loop of links starts again.
    """
    chain: list[Path] = []
    while True:
        # A relative link starts at the real folder that holds it. Resolving that folder also
        # gives every link one spelling, so a loop is always found.
        path = path.parent.resolve() / path.name
        if path in chain:
            return chain
        chain.append(path)
        try:
            path = path.parent / path.readlink()
        except (OSError, ValueError):
            # Not a link, or no such file. Windows raises ValueError for a file with another kind
            # of reparse point, for example a deduplicated one.
            return chain
