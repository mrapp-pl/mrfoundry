"""Program entry of ``mrf-app``: a child process of the window does not load Qt.

:mod:`multiprocessing` starts a child process with ``spawn``, which first runs the main script of
the program again, without its ``if __name__ == "__main__"`` block. The console script ``mrf-app``
of Linux and macOS imports its entry function outside that block, so each analysis process and each
STEP reader loaded Qt with :mod:`mrfoundry.app.main` (#2793). Here that import runs only when the
program starts. ``python -m mrfoundry.app`` and the bundle (``installer/mrfoundry_app.py``) have no
such second import.
"""


def main() -> int:
    """Run the desktop application; return its exit code (:func:`mrfoundry.app.main.main`)."""
    from mrfoundry.app.main import main as run_app

    return run_app()
