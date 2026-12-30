"""A made-up project, input file and profile for the tests of the solidification windows.

Every value is FICTITIOUS (``fictitious_solidification.py``). A separate module, so that the tests
of the dialog and those of the main window share it.
"""

import importlib
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import trimesh

from mrfoundry.app import cli
from mrfoundry.app.child_jobs import ChildJob

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")
job_helpers = importlib.import_module("solidification_job_helpers")

_WAIT_S = 120.0
_EDGE_MM = 40.0

BODIES = f"""
[[bodies]]
name = "riser 1"
role = "riser"
file = "riser.stl"
unit = "mm"

[[bodies]]
name = "plate"
role = "chill"
file = "chill.stl"
unit = "mm"
material = "{fake.CHILL}"
"""
INPUTS: str = fake.INPUTS + BODIES


_EARLY = re.compile(
    r"note on body (?P<name>.+): riser '(?P=name)' was solid after (?P<time>\S+) s, before the "
    r"casting \((?:(?P<casting>\S+) s|part of it not solid at the end of the run, (?P<end>\S+) s)"
    r"\): from then on it feeds nothing(?P<more>\. The casting model holds separate bodies, .+)?"
)
"""The note of ``mrf solidify`` on a riser that was solid before the casting, all of it."""


class Bench:
    """A folder with a cube, a riser on it, a chill beside it, a profile and an input file."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.project = folder / "cube.mrcast"
        self.profile = folder / "profile"
        self.inputs = folder / "in.toml"
        self.results = folder / "out.h5"
        self.release = folder.parent / "release"

    def make(self) -> "Bench":
        self.folder.mkdir()
        for name, low, high in (
            ("cube", (0, 0, 0), (_EDGE_MM,) * 3),
            ("riser", (10, 10, _EDGE_MM), (30, 30, 60)),
            ("chill", (_EDGE_MM, 10, 10), (50, 30, 30)),
        ):
            mesh = trimesh.creation.box(bounds=(low, high))
            if name == "riser":
                mesh.invert()  # its import gives a warning
            mesh.export(self.folder / f"{name}.stl")
        fake.write_profile(self.profile)
        for args in (
            ("import", self.folder / "cube.stl", "-o", self.project, "--unit", "mm"),
            ("set-alloy", self.project, "--alloy", fake.ALLOY, "--profile", self.profile),
        ):
            assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK
        self.write(INPUTS)
        return self

    def write(self, text: str) -> None:
        self.inputs.write_text(text, "utf-8")

    def held(self, make: Callable[..., Any], point: str) -> Callable[..., Any]:
        """``make``, whose jobs stop at ``point`` until :meth:`let_go`."""

        def make_held(*args: Any, **kwargs: Any) -> ChildJob[Any]:
            job: ChildJob[Any] = make(*args, **kwargs)
            job._args = (job._job, point, str(self.release), *job._args)
            job._job = job_helpers.hold
            return job

        return make_held

    def let_go(self) -> None:
        self.release.touch()


def wait_until(qapp: "QApplication", done: Callable[[], object]) -> None:
    """Run the event loop until ``done()``."""
    deadline = time.monotonic() + _WAIT_S
    while not done():
        assert time.monotonic() < deadline
        qapp.processEvents()
        time.sleep(0.001)


def notes_of(lines: list[str], language: str) -> list[str]:
    """The notes that the window should have for the ones that the command printed in ``lines``."""
    notes = []
    for line in lines:
        if not line.startswith("note on body "):
            continue
        note = _EARLY.fullmatch(line)
        assert note is not None, line
        name, time_s, casting_s, end_s, more = note.group("name", "time", "casting", "end", "more")
        if language == "en":
            first = casting_s and f"{casting_s} s"
            first = first or f"part of it not solid at the end of the run, {end_s} s"
            text = (
                f"Riser ({name}) was solid after {time_s} s, before the casting ({first}): from "
                f"then on it feeds nothing{more or ''}."
            )
        else:
            time_s, casting_s, end_s = (
                value and value.replace(".", ",") for value in (time_s, casting_s, end_s)
            )
            first = casting_s and f"{casting_s} s"
            first = first or f"część odlewu nie zakrzepła do końca symulacji, {end_s} s"
            text = (
                f"Nadlew ({name}) zakrzepł po {time_s} s, przed odlewem ({first}): od tej chwili "
                "niczego nie zasila."
            )
            if more:
                text += (
                    " Model odlewu zawiera oddzielne bryły, a nadlew porównano ze wszystkimi "
                    "razem: odlew, który ten nadlew zasila, mógł zakrzepnąć wcześniej."
                )
        notes.append(text)
    return notes
