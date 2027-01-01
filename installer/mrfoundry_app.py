"""Entry script of the bundled desktop app (PyInstaller); same as ``mrf-app``."""

import multiprocessing

# First: in the bundle, a STEP reader process (mrfoundry.cad.step_read_process) starts this
# same executable, and freeze_support() runs that process's work instead of the program.
multiprocessing.freeze_support()

from mrfoundry.app.main import main  # noqa: E402 - after freeze_support()

raise SystemExit(main())
