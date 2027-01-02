"""The parts of the panel "Gating system" as bodies of the solidification simulation.

The gating system is a :class:`~mrfoundry.app.main_window_riser_bodies.BodySource` beside the list
of risers; that module has all that the sources share. The models come from
:func:`mrfoundry.app.gating_bodies.build_gating_models`.

**The filter is no body.** The runner goes through it full of metal. The user is told so at the
click, before anything is built, and below the button while the panel has a filter. A change of
the filter alone changes no body, so the bodies stay those of the present gating system.

**The top of the sprue is taken as open**, because the metal is poured in there. The form then asks
for the condition of the open metal surface, and a run without it is refused, so this choice never
goes unnoticed. The user clears "The top is open" when the mold covers the sprue, and it stays so
when the parts are taken again.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication

from mrfoundry.app.gating_part_record import GatingParts, PartKind
from mrfoundry.app.main_window_riser_bodies import (
    BodySource,
    BuiltBody,
    BuiltModels,
    choose,
)
from mrfoundry.workflow import BodyRole

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_input_form import BodyRow
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
    from mrfoundry.geometry import SurfaceMesh
    from mrfoundry.project import LoadedProject
    from mrfoundry.workflow import StageReporter

__all__ = ["GATING_SOURCE", "JOB_GATING_BODIES"]

JOB_GATING_BODIES: Final = "gating_bodies"
"""The models of the gating system are built (a kind of job, ``MainWindow.job_finished``)."""


def _without_filter(parts: GatingParts) -> GatingParts:
    return parts.model_copy(update={"filter": None})


class _GatingSource(BodySource):
    """The parts of the panel "Gating system"."""

    role = BodyRole.GATING
    job = JOB_GATING_BODIES
    log_name = "models of the gating system"

    def present(self, window: MainWindow) -> object:
        return _without_filter(window.gating_parts_panel.parts())

    def incomplete_text(self, window: MainWindow) -> str:
        panel = window.gating_parts_panel
        if panel.is_complete and not _without_filter(panel.parts()).is_empty:
            return ""
        needed = QCoreApplication.translate(
            "MainWindow",
            'The parts are taken from the panel "Gating system" (Analysis > Gating system) only '
            "when there is a sprue, a runner or an ingate and every part is complete.",
        )
        return f"{panel.status_text()}\n\n{needed}"

    def may_take(self, window: MainWindow, form: SolidificationInputPanel) -> bool:
        if window.gating_parts_panel.parts().filter is None:
            return True
        go_on = QCoreApplication.translate("MainWindow", "Take the parts without the filter")
        return choose(form, self.title(), _filter_text(), go_on) is not None

    def builder(
        self, window: MainWindow, project: Path, held: LoadedProject, mesh: SurfaceMesh
    ) -> Callable[[StageReporter], BuiltModels]:
        from mrfoundry.app.gating_bodies import build_gating_models

        parts = window.gating_parts_panel.parts()

        def build(report_stage: StageReporter) -> BuiltModels:
            models = build_gating_models(project, held, parts, report_stage)
            return BuiltModels(
                made_from=_without_filter(parts),
                bodies=[
                    BuiltBody(name, content, open_top=name == PartKind.SPRUE)
                    for name, content in models.contents.items()
                ],
                notes=partial(_notes, models.surface_only, models.unattached, models.unconnected),
                project=models.project,
            )

        return build

    def keeps_top(self) -> bool:
        return True

    def form_notes(self, window: MainWindow, rows: Sequence[BodyRow]) -> list[str]:
        texts = []
        if window.gating_parts_panel.parts().filter is not None:
            texts.append(_filter_text())
        if any(row.name.value == PartKind.SPRUE and row.open_top.box.isChecked() for row in rows):
            texts.append(
                QCoreApplication.translate(
                    "MainWindow",
                    "The top of the sprue is taken as open to the air, because the metal is poured "
                    'in there. Clear "The top is open" of that body if the mold covers it.',
                )
            )
        return texts

    def refused_text(self, error: BaseException) -> str:
        from mrfoundry.app.gating_bodies import GatingModelError, GatingRefusal

        if not isinstance(error, GatingModelError):
            return ""
        if error.refusal is GatingRefusal.APART:
            return QCoreApplication.translate(
                "MainWindow",
                "Without contact with any other part, or only along a line or at a point: {names}. "
                'Correct the position or the size in the panel "Gating system".',
            ).format(names=_part_names(error.parts))
        if error.refusal is GatingRefusal.CASTING_APART:
            return QCoreApplication.translate(
                "MainWindow",
                "No part touches the casting, or only along a line or at a point: {names}. "
                'Correct the position or the size in the panel "Gating system".',
            ).format(names=_part_names(error.parts))
        return QCoreApplication.translate(
            "MainWindow",
            "The model of the gating system could not be made: {names}. See the details.",
        ).format(names=_part_names(error.parts))

    def title(self) -> str:
        return QCoreApplication.translate("MainWindow", "Parts of the gating system")

    def other_model_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window shows another casting model than the one for which these inputs were "
            "opened. The parts of the gating system belong to that other model.",
        )

    def unknown_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "Some bodies look like parts of a gating system, but the input file does not say of "
            "which one. Press the button to take the present gating system.",
        )

    def outdated_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The gating bodies are not those of the present gating system: they come from earlier "
            "parts. Press the button again to take the present ones.",
        )

    def save_first_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The models of the gating system are written into the folder of the input file, and "
            "these inputs have no file yet. Save the inputs first?",
        )

    def uncertain_text(self, names: str) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "These bodies look like parts of an earlier gating system, but they were changed or "
            "read from a file, so it is not certain: {names}.\n\nReplace them with the parts of "
            "the present gating system, or keep them as well?",
        ).format(names=names)

    def replace_text(self, folder: Path, names: str) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "These files already exist in the folder {folder}: {names}.\n\nReplace them with the "
            "models of the gating system? Cancel writes nothing and keeps the bodies of the "
            "inputs.",
        ).format(folder=folder, names=names)

    def done_text(self, count: int) -> str:
        return QCoreApplication.translate(
            "MainWindow", "Parts of the gating system taken as bodies of the simulation: {count}"
        ).format(count=count)


def _filter_text() -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "The filter does not become a body. The simulation has the runner full of metal where the "
        "filter stands.",
    )


def _notes(surface_only: bool, unattached: Sequence[str], unconnected: Sequence[str]) -> list[str]:
    """What the form says about the contacts of the bodies."""
    texts = []
    if unconnected and surface_only:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "No ingate joins these parts to the casting: {names}. Check the positions in the "
                'panel "Gating system".',
            ).format(names=_part_names(unconnected))
        )
    elif unconnected:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "Not connected to the casting, also not through other parts: {names}. Check the "
                'positions in the panel "Gating system".',
            ).format(names=_part_names(unconnected))
        )
    if surface_only:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The casting model is not a single closed STEP solid, so the parts were checked "
                "against each other only. Not checked: whether a part touches the casting.",
            )
        )
    if unattached:
        texts.append(
            QCoreApplication.translate(
                "MainWindow", "Without contact with any other part: {names}."
            ).format(names=_part_names(unattached))
        )
    return texts


def _part_names(names: Sequence[str]) -> str:
    """The names of parts as the panel shows them."""
    texts = []
    for name in names:
        kind, _, number = name.partition("_")
        if kind == PartKind.SPRUE:
            texts.append(QCoreApplication.translate("GatingPartsPanel", "Sprue"))
        elif kind == PartKind.RUNNER:
            texts.append(QCoreApplication.translate("GatingPartsPanel", "Runner"))
        else:
            ingate = QCoreApplication.translate("GatingPartsPanel", "Ingate {number}")
            texts.append(ingate.format(number=number))
    return ", ".join(texts)


GATING_SOURCE: Final[BodySource] = _GatingSource()
"""The parts of the gating system."""
