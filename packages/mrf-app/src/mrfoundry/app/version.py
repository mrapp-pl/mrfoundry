"""The version of the installed ``mrf-app`` distribution.

This module does not import Qt or VTK, so the desktop app (About box,
``QCoreApplication.setApplicationVersion``) and the ``mrf`` CLI (``mrf --version``) share one
function without the CLI loading the GUI stack.
"""

from importlib.metadata import PackageNotFoundError, version

__all__ = ["app_version"]


def app_version() -> str:
    """Return the installed version of the ``mrf-app`` distribution."""
    try:
        return version("mrf-app")
    except PackageNotFoundError:
        return "0.0.0"
