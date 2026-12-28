"""Composition root of the model import: the reader registry of the app and the CLI.

ADR 0008: every casting model is read through ``mrfoundry.workflow.import_casting_model``
with a reader registry passed in by the caller. The desktop app and the ``mrf`` CLI build it
here, from the STL reader of ``mrfoundry.geometry`` and the STEP reader of ``mrfoundry.cad``.
Readers are not discovered through package entry points.

``mrfoundry.cad`` is imported statically, so import-linter sees this path to OCP. The contract
"Only mrfoundry.cad imports OCP" names this module as an allowed exception (``ignore_imports``
in ``pyproject.toml``); no other module of ``mrf-app`` may import ``mrfoundry.cad``, except the
bundle smoke test and :mod:`mrfoundry.app.step_export`. The import sits inside
the ``read`` method of the registered STEP reader, and inside :func:`close_idle_step_readers` for
a program that has loaded the package already. So neither importing this module nor building the
registry loads OCP: only reading a STEP file does, and an STL file is read without it (issue
#2689). The module does not import Qt, so the CLI can use it without a
display.

Reading a model takes time, and the first STEP file also loads OCP (about a second), so the
desktop app does not read on its GUI thread: its file dialogs ask :func:`model_format_for`
(which reader a file needs and whether it declares its unit), and its background jobs get the
registry through a :class:`ReaderRegistryProvider`.
"""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mrfoundry.geometry.model_readers import (
    ReaderRegistry,
    StlReader,
    SurfaceMeshReadResult,
)

__all__ = [
    "STEP_SUFFIXES",
    "ModelFormat",
    "ReaderRegistryProvider",
    "build_reader_registry",
    "close_idle_step_readers",
    "model_format_for",
]


def build_reader_registry() -> ReaderRegistry:
    """Return a new registry with every format the app reads: STL and STEP (``.step``, ``.stp``).

    This does not load OCP; reading a STEP file does.
    """
    return ReaderRegistry([StlReader(), _LazyStepReader()])


@dataclass(frozen=True)
class ModelFormat:
    """What a reader of :func:`build_reader_registry` is, without the reader itself.

    It has the attributes of ``mrfoundry.geometry.model_readers.SurfaceMeshReader`` that the
    file dialogs need; it cannot read files.

    Attributes:
        name: Short name of the reader, e.g. ``"stl"``.
        suffixes: Lower-case file suffixes the reader handles.
        declares_units: Whether files of this format declare their length unit themselves.
    """

    name: str
    suffixes: frozenset[str]
    declares_units: bool

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Always fail: a format description reads nothing (use the real registry)."""
        raise NotImplementedError(f"{self.name} is a format description, not a reader")


# The STEP reader of mrfoundry.cad as the registry sees it. Its class attributes cannot be read
# without loading OCP; a test checks that they match.
_STEP_FORMAT: Final = ModelFormat(
    name="step", suffixes=frozenset({".step", ".stp"}), declares_units=True
)

STEP_SUFFIXES: Final = _STEP_FORMAT.suffixes
"""File suffixes of STEP files (lower case), without loading OCP."""


class _LazyStepReader:
    """The STEP reader of ``mrfoundry.cad``, which is imported when a file is read."""

    name = _STEP_FORMAT.name
    suffixes = _STEP_FORMAT.suffixes
    declares_units = _STEP_FORMAT.declares_units

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Read ``path`` with ``mrfoundry.cad.StepReader``, which documents the errors."""
        from mrfoundry.cad import StepReader  # loads OCP; allowed edge, see the module docstring

        return StepReader().read(path, source_unit)


def close_idle_step_readers() -> None:
    """End the idle STEP reader process of this program, if there is one.

    See ``mrfoundry.cad.close_idle_step_readers``. For a job that has read its last model. It does
    not load OCP: a program that has not loaded ``mrfoundry.cad`` has read no STEP file.
    """
    if "mrfoundry.cad" in sys.modules:
        from mrfoundry.cad import close_idle_step_readers as close  # allowed edge, as above

        close()


_FORMATS: Final = ReaderRegistry(
    [
        ModelFormat(
            name=StlReader.name,
            suffixes=StlReader.suffixes,
            declares_units=StlReader.declares_units,
        ),
        _STEP_FORMAT,
    ]
)


def model_format_for(path: str | Path) -> ModelFormat:
    """Return the format of ``path`` as :func:`build_reader_registry` would choose its reader.

    The lookup is the registry's own (by suffix, case-insensitive), so an unsupported file
    raises the same error as ``ReaderRegistry.reader_for``. OCP is not loaded.

    Raises:
        mrfoundry.geometry.model_readers.UnsupportedFormatError: No reader handles the
            suffix.
    """
    found = _FORMATS.reader_for(path)
    assert isinstance(found, ModelFormat)
    return found


class ReaderRegistryProvider:
    """Builds the reader registry on first use, once, from any thread.

    The desktop app hands it to its background jobs, which call it to get the registry and
    read the model with it, so loading OCP for a STEP file does not freeze the GUI thread.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._registry: ReaderRegistry | None = None

    @property
    def is_built(self) -> bool:
        """Whether the registry has been built already."""
        return self._registry is not None

    def __call__(self) -> ReaderRegistry:
        """Return the registry, building it with :func:`build_reader_registry` the first time."""
        with self._lock:
            if self._registry is None:
                self._registry = build_reader_registry()
            return self._registry
