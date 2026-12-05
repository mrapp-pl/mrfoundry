"""Composition root of the model import: the reader registry of the app and the CLI.

ADR 0008: every casting model is read through ``mrfoundry.workflow.import_casting_model``
with a reader registry passed in by the caller. The desktop app and the ``mrf`` CLI build it
here, from the STL reader of ``mrfoundry.geometry`` and the STEP reader of ``mrfoundry.cad``.
Readers are not discovered through package entry points.

``mrfoundry.cad`` is imported by name, in this one function. The import-linter contract
"Only mrfoundry.cad imports OCP" also forbids indirect imports from ``mrfoundry.app``, so a
static ``from mrfoundry.cad import StepReader`` here would break it. Until that contract
names this composition root as its exception (an owner decision, see ADR 0008), this is the
only place in ``mrf-app`` that loads ``mrfoundry.cad``. The module does not import Qt, so
the CLI can use it without a display.
"""

from __future__ import annotations

import importlib
from typing import Final

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader, SurfaceMeshReader

__all__ = ["CAD_PACKAGE", "build_reader_registry"]

CAD_PACKAGE: Final = "mrfoundry.cad"
"""The package that provides the STEP reader (the only package that imports OCP)."""


def build_reader_registry() -> ReaderRegistry:
    """Return a new registry with every format the app reads: STL and STEP (``.step``, ``.stp``).

    Raises:
        TypeError: The STEP reader of ``mrfoundry.cad`` does not satisfy the reader protocol.
    """
    registry = ReaderRegistry([StlReader()])
    cad = importlib.import_module(CAD_PACKAGE)
    step_reader = cad.StepReader()
    if not isinstance(step_reader, SurfaceMeshReader):  # pragma: no cover - guarded by tests
        raise TypeError(f"{CAD_PACKAGE}.StepReader is not a surface mesh reader")
    registry.register(step_reader)
    return registry
