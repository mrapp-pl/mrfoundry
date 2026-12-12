"""Entry script of the bundled command-line tool (PyInstaller); same as ``mrf``."""

import multiprocessing

# First: in the bundle, a STEP reader process (mrfoundry.cad.step_io) starts this same
# executable, and freeze_support() runs that process's work instead of the program.
multiprocessing.freeze_support()

from mrfoundry.app.cli import main  # noqa: E402 - after freeze_support()

raise SystemExit(main())
