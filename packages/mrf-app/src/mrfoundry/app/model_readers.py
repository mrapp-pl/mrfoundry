"""Composition root of the model import: the reader registry of the app and the CLI.

ADR 0008: every casting model is read through ``mrfoundry.workflow.import_casting_model``
with a reader registry passed in by the caller. The desktop app and the ``mrf`` CLI build it
here, from the STL reader of ``mrfoundry.geometry`` and the STEP reader of ``mrfoundry.cad``.
Readers are not discovered through package entry points.

``mrfoundry.cad`` is imported statically, so import-linter sees this path to OCP. The contract
"Only mrfoundry.cad imports OCP" names this module as an allowed exception (``ignore_imports``
in ``pyproject.toml``); no other module of ``mrf-app`` may import ``mrfoundry.cad``, except the
bundle smoke test. The import sits inside :func:`build_reader_registry`, so importing the CLI
does not load OCP. The module does not import Qt, so the CLI can use it without a display.
"""

from __future__ import annotations

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader

__all__ = ["build_reader_registry"]


def build_reader_registry() -> ReaderRegistry:
    """Return a new registry with every format the app reads: STL and STEP (``.step``, ``.stp``)."""
    from mrfoundry.cad import StepReader  # loads OCP; allowed edge, see the module docstring

    registry = ReaderRegistry([StlReader()])
    registry.register(StepReader())
    return registry
