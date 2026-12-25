"""Side panel with the eleven workflow steps of the open project and their state.

The panel is read only. It lists the steps of
:class:`~mrfoundry.app.workflow_status.WorkflowStep` in order, one row each: the step number
and name, its state (done, not set, not available yet, not tracked) and, where
:func:`~mrfoundry.app.workflow_status.workflow_status` gives one, the reason. The states and
reasons come from what the ``.mrcast`` project stores (see
:mod:`mrfoundry.app.workflow_status`); this module maps them to translated words. For step 6 it
also tells an analysis from before the import turned triangles from the other outdated ones.

The window calls :meth:`WorkflowStepsPanel.set_project` whenever the open project
changes: when a project is opened, created or saved, after an analysis is stored, and
after a change such as the mold top or the parting plane.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.analysis_version_text import predates_triangle_repair
from mrfoundry.app.side_panel import fit_width_to_body, set_scrollable_body
from mrfoundry.app.workflow_status import (
    StepReason,
    StepState,
    StepStatus,
    WorkflowStep,
    workflow_status,
)
from mrfoundry.project import LoadedProject

__all__ = ["WorkflowStepsPanel"]

_COLUMN_COUNT = 3
_STATE_COLUMN = 1
_REASON_COLUMN = 2


def _only_triangles_outdate_analysis(loaded: LoadedProject | None) -> bool:
    """Whether an outdated step 6 has only the triangles that the import turns today as its cause.

    ``loaded`` is a project whose step 6 needs a new analysis. The step would be done without the
    import warning that tells such analyses
    (:func:`~mrfoundry.app.analysis_version_text.predates_triangle_repair`): one of them fits the
    current model and modulus method.
    """
    if loaded is None or not any(map(predates_triangle_repair, loaded.project.analyses)):
        return False
    analyses = [
        record.model_copy(update={"warnings": []}) if predates_triangle_repair(record) else record
        for record in loaded.project.analyses
    ]
    project = loaded.project.model_copy(update={"analyses": analyses})
    status = workflow_status(replace(loaded, project=project))[WorkflowStep.MODULUS_ANALYSIS - 1]
    return status.state is StepState.DONE


class WorkflowStepsPanel(QDockWidget):
    """Dock widget with the state of the eleven workflow steps of the open project.

    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workflowStepsPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._statuses: list[StepStatus] = workflow_status(None)
        self._only_triangles_outdate_analysis = False

        body = QWidget(self)
        layout = QVBoxLayout(body)
        self.note_label = QLabel(body)
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)
        self.steps_list = QTreeWidget(body)
        self.steps_list.setColumnCount(_COLUMN_COUNT)
        self.steps_list.setRootIsDecorated(False)
        self.steps_list.setUniformRowHeights(True)
        self.steps_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # In the Tab chain, so keyboard and screen reader users reach the steps; the arrow
        # keys move between them without selecting anything (the list stays read only).
        self.steps_list.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for _status in self._statuses:
            self.steps_list.addTopLevelItem(QTreeWidgetItem())
        layout.addWidget(self.steps_list, 1)
        self.scroll_area = set_scrollable_body(self, body)
        self.retranslate_ui()

    # -- state -------------------------------------------------------------------------

    def set_project(self, loaded: LoadedProject | None) -> None:
        """Show the state of the workflow steps of ``loaded`` (``None``: no project)."""
        self._statuses = workflow_status(loaded)
        # Asked only when needed: it can hash the model file.
        reasons = [status.reason for status in self._statuses]
        self._only_triangles_outdate_analysis = (
            StepReason.ANALYSIS_NEEDS_RERUN in reasons and _only_triangles_outdate_analysis(loaded)
        )
        self.retranslate_ui()

    @property
    def statuses(self) -> list[StepStatus]:
        """The shown state of each step, in step order."""
        return list(self._statuses)

    def row_texts(self, step: WorkflowStep) -> list[str]:
        """Return the texts of the row of ``step``: step, state and reason."""
        item = self.steps_list.topLevelItem(int(step) - 1)
        if item is None:
            raise IndexError(f"no row for step {step}")
        return [item.text(column) for column in range(_COLUMN_COUNT)]

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        title = self.tr("Workflow steps")
        self.setWindowTitle(title)
        self.steps_list.setAccessibleName(title)
        self.note_label.setText(
            self.tr("The state of each step as stored in the project file (read only).")
        )
        self.steps_list.setHeaderLabels([self.tr("Step"), self.tr("State"), self.tr("Reason")])
        for index, status in enumerate(self._statuses):
            item = self.steps_list.topLevelItem(index)
            if item is None:
                continue
            reason = self.reason_text(status.reason) if status.reason is not None else ""
            item.setText(0, self.step_text(status.step))
            item.setText(_STATE_COLUMN, self.state_text(status.state))
            item.setText(_REASON_COLUMN, reason)
            for column in range(_COLUMN_COUNT):
                item.setToolTip(column, reason)
        self._fit_columns()

    def _fit_columns(self) -> None:
        """Size each column to its header and contents, and the list to all columns."""
        tree = self.steps_list
        header = tree.header()
        width = 2 * tree.frameWidth() + tree.verticalScrollBar().sizeHint().width()
        for column in range(_COLUMN_COUNT):
            tree.resizeColumnToContents(column)
            width += max(tree.sizeHintForColumn(column), header.sectionSizeHint(column))
        tree.setMinimumWidth(width)
        fit_width_to_body(self.scroll_area)

    def step_text(self, step: WorkflowStep) -> str:
        """Return the number and name of ``step``, for example "1. Import"."""
        names = {
            WorkflowStep.IMPORT: self.tr("Import"),
            WorkflowStep.ORIENTATION: self.tr("Orientation"),
            WorkflowStep.PARTING: self.tr("Parting"),
            WorkflowStep.ALLOY_AND_MOLD: self.tr("Alloy and mold"),
            WorkflowStep.MESH: self.tr("Mesh"),
            WorkflowStep.MODULUS_ANALYSIS: self.tr("Modulus analysis"),
            WorkflowStep.RISERS: self.tr("Risers"),
            WorkflowStep.GATING: self.tr("Gating system"),
            WorkflowStep.YIELD: self.tr("Yield"),
            WorkflowStep.STEP_EXPORT: self.tr("STEP"),
            WorkflowStep.REPORT: self.tr("Report"),
        }
        return f"{int(step)}. {names[step]}"  # the same form in every language

    def state_text(self, state: StepState) -> str:
        """Return the translated name of ``state``."""
        texts = {
            StepState.DONE: self.tr("Done"),
            StepState.NOT_SET: self.tr("Not set"),
            StepState.NOT_AVAILABLE_YET: self.tr("Not available yet"),
            StepState.NOT_TRACKED: self.tr("Not tracked"),
        }
        return texts[state]

    def reason_text(self, reason: StepReason) -> str:
        """Return the translated reason why a step of the shown project is not done."""
        if reason is StepReason.ANALYSIS_NEEDS_RERUN and self._only_triangles_outdate_analysis:
            return self.tr(
                "Analysis stored before the import turned triangles facing the wrong way; "
                "run it again."
            )
        texts = {
            StepReason.MOLD_TOP_NOT_SET: self.tr(
                "The parting plane needs the mold top of step 2 first."
            ),
            StepReason.ALLOY_NOT_SET: self.tr("No alloy is set in the project."),
            StepReason.MESH_NOT_STORED: self.tr(
                "A generated mesh is not saved in the project file, so its state is unknown."
            ),
            StepReason.ANALYSIS_NEEDS_RERUN: self.tr(
                "No stored analysis fits the current model and modulus method; "
                "run the analysis again."
            ),
            StepReason.NEEDS_RISER_RULES: self.tr("The program does not size risers yet."),
            StepReason.GATING_NOT_STORED: self.tr(
                "A gating calculation is not saved in the project file, so its state is unknown."
            ),
            StepReason.YIELD_NOT_STORED: self.tr(
                "The yield for the entered gating mass and riser volumes is not saved."
            ),
            StepReason.MODEL_NOT_STEP: self.tr(
                "The model is not a STEP file, so the project has no solid to export."
            ),
            StepReason.STEP_SOLID_NOT_STORED: self.tr(
                "The solid of the STEP model was not stored when the project was made."
            ),
            StepReason.REPORT_NOT_STORED: self.tr(
                "A report is not saved in the project file, so its state is unknown."
            ),
        }
        return texts[reason]
