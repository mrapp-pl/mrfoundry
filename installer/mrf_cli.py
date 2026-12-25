"""Entry script of the bundled command-line tool (PyInstaller); same as ``mrf``."""

import multiprocessing

# First: in the bundle, a STEP reader process (mrfoundry.cad.step_read_process) starts this
# same executable, and freeze_support() runs that process's work instead of the program.
multiprocessing.freeze_support()

# Imports only the standard library; it imports mrfoundry.app.cli itself and handles a Ctrl-C
# during that import (mrfoundry.app.cli_entry).
from mrfoundry.app.cli_entry import main  # noqa: E402 - after freeze_support()

raise SystemExit(main())
