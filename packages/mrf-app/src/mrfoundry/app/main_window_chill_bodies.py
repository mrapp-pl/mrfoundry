"""The chills of the panel "Chills" as bodies of the solidification simulation.

The chills are a :class:`~mrfoundry.app.main_window_riser_bodies.BodySource` beside the list of
risers and the gating system; that module has all that the three share. The models come from
:func:`mrfoundry.app.chill_bodies.build_chill_models`.

Each body gets the material ID of its chill. Whether the foundry profile has that material, and the
heat transfer coefficient between it and the metal, is checked by the estimate, as for a chill that
the user enters by hand. Nothing is filled in for what is missing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication

from mrfoundry.app.main_window_riser_bodies import BodySource, BuiltBody, BuiltModels
from mrfoundry.workflow import BodyRole

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_input_form import BodyRow
    from mrfoundry.geometry import SurfaceMesh
    from mrfoundry.project import LoadedProject
    from mrfoundry.workflow import StageReporter

__all__ = ["CHILL_SOURCE", "JOB_CHILL_BODIES"]

JOB_CHILL_BODIES: Final = "chill_bodies"
"""The models of the chills are built (a kind of background job, ``MainWindow.job_finished``)."""


class _ChillSource(BodySource):
    """The chills of the panel "Chills"."""

    role = BodyRole.CHILL
    job = JOB_CHILL_BODIES
    log_name = "models of the chills"

    def present(self, window: MainWindow) -> object:
        return window.chill_panel.chills().chills

    def incomplete_text(self, window: MainWindow) -> str:
        panel = window.chill_panel
        if panel.is_complete and panel.chills().chills:
            return ""
        needed = QCoreApplication.translate(
            "MainWindow",
            'The chills are taken from the panel "Chills" (Analysis > Chills) only when there is '
            "at least one chill and every chill is complete, with its material.",
        )
        return f"{panel.status_text()}\n\n{needed}"

    def builder(
        self, window: MainWindow, project: Path, held: LoadedProject, mesh: SurfaceMesh
    ) -> Callable[[StageReporter], BuiltModels]:
        from mrfoundry.app.chill_bodies import build_chill_models, chill_file_words

        chills = window.chill_panel.chills().chills

        def build(report_stage: StageReporter) -> BuiltModels:
            models = build_chill_models(project, held, mesh, chills, report_stage)
            words = chill_file_words(chill.name for chill in models.chills)
            return BuiltModels(
                made_from=models.chills,
                bodies=[
                    BuiltBody(chill.name, content, material=chill.material_id, file_word=word)
                    for chill, content, word in zip(
                        models.chills, models.contents, words, strict=True
                    )
                ],
                notes=tuple,
                project=models.project,
            )

        return build

    def notes_before(self, window: MainWindow) -> list[str]:
        return self.form_notes(window, ()) if window.chill_panel.chills().chills else []

    def form_notes(self, window: MainWindow, rows: Sequence[BodyRow]) -> list[str]:
        return [
            QCoreApplication.translate(
                "MainWindow",
                "Where a chill reaches into the metal, the simulation counts the shared volume as "
                "metal, and it warns when that is more than a small part of the chill. Not checked "
                "here: whether a chill lies on the casting with its whole contact face.",
            )
        ]

    def refused_text(self, error: BaseException) -> str:
        from mrfoundry.app.chill_bodies import ChillModelError, ChillRefusal

        if not isinstance(error, ChillModelError):
            return ""
        names = error.chills
        if error.refusal is ChillRefusal.OVERLAP:
            return QCoreApplication.translate(
                "MainWindow",
                'The chills {first} and {second} overlap. Correct them in the panel "Chills".',
            ).format(first=names[0], second=names[1])
        if error.refusal is ChillRefusal.APART:
            return QCoreApplication.translate(
                "MainWindow",
                "The chill {name} does not touch the casting. Correct the middle of its contact "
                'face or its direction in the panel "Chills".',
            ).format(name=names[0])
        return QCoreApplication.translate(
            "MainWindow", "The model of the chill could not be made: {names}. See the details."
        ).format(names=", ".join(names))

    def title(self) -> str:
        return QCoreApplication.translate("MainWindow", "Chills of the panel")

    def other_model_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window shows another casting model than the one for which these inputs were "
            "opened. The chills of the panel belong to that other model.",
        )

    def unknown_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "Some bodies look like chills of the panel, but the input file does not say which "
            "chills the panel had then. Press the button to take the present ones.",
        )

    def outdated_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The chill bodies are not the present chills of the panel: they come from an older "
            "list. Press the button again to take the present ones.",
        )

    def save_first_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The models of the chills are written into the folder of the input file, and these "
            "inputs have no file yet. Save the inputs first?",
        )

    def uncertain_text(self, names: str) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "These bodies look like earlier chills of the panel, but they were changed or read "
            "from a file, so it is not certain: {names}.\n\nReplace them with the present chills "
            "of the panel, or keep them as well?",
        ).format(names=names)

    def replace_text(self, folder: Path, names: str) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "These files already exist in the folder {folder}: {names}.\n\nReplace them with the "
            "models of the chills? Cancel writes nothing and keeps the bodies of the inputs.",
        ).format(folder=folder, names=names)

    def done_text(self, count: int) -> str:
        return QCoreApplication.translate(
            "MainWindow", "Chills taken as bodies of the simulation: {count}"
        ).format(count=count)


CHILL_SOURCE: Final[BodySource] = _ChillSource()
"""The chills of the panel."""
