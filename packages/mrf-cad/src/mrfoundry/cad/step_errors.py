"""The errors of STEP import and export.

Every module of the STEP code can import them from here. Other code takes them from
:mod:`mrfoundry.cad`.
"""

from __future__ import annotations


class StepError(RuntimeError):
    """A STEP file could not be read or written."""


class InvalidShapeError(StepError):
    """The shape failed OCCT's validity check and was not exported."""


class StepVerificationError(StepError):
    """The STEP file just written, read back, differs from the shape that was written."""


class StepReadTimeoutError(StepError):
    """OCCT did not finish reading a STEP file within the time limit; the read was stopped."""


class StepReadCrashError(StepError):
    """The process that reads a STEP file with OCCT could not start or stopped before it answered.

    The message tells the two cases apart. In the first one the file was not read.
    """
