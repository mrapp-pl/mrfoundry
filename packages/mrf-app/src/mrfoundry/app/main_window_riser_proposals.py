"""Riser proposals of the main window: the panel, its job and taking risers into the list.

A block of :mod:`mrfoundry.app.main_window` in its own module, on the pattern of
:mod:`mrfoundry.app.main_window_gating`: functions that take the window as their first argument.
Every number comes from :func:`mrfoundry.workflow.propose_risers`, which gets the zones that the
panel "Feeding zones" shows, and from :func:`mrfoundry.workflow.place_risers`, which looks for the
places of these risers when the project has a mold top.

**What belongs together.** The window keeps the :class:`ProposalRequest` of the proposals it shows.
As soon as the zones, the inputs or the mold top are others, the proposals are removed and a note
says so (:func:`update_riser_proposals`), so an old proposal is never there to be taken. Another
mold top changes only the places, but the sizes go too: risers without their places would look like
risers that have none.

**Which analysis is current** is decided by the rule of ``mrf propose-risers``
(``_current_analysis``), when the zones appear and again before the risers are proposed or taken.
An analysis of a model without a project was calculated just now, so it is current.

**The job.** The choice of the risers finds the feeding routes again for every riser, which takes
seconds on a casting with dozens of zones, and the search for the places can take longer on a fine
mesh. Both therefore run in one background job.

**Taken once.** The window remembers which riser of the list came from which proposal. The same
proposal, also when it was calculated again, is not added a second time while that riser is in the
list. After the user has deleted the riser, it can be taken again. A riser of a list that was opened
from a file has no proposal; it counts as the first proposal with its diameter and height. When a
riser with another size was taken for the same hot spot, the panel says so. A riser of the list is
never changed from here, so one that was taken without a place, or moved since, stays as it is.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QByteArray, QCoreApplication, QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

from mrfoundry.app import main_window_gating, main_window_risers
from mrfoundry.app.analysis_version_text import analyzed_in_another_size, newer_analysis_version
from mrfoundry.app.cli_propose_risers import _current_analysis
from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.recent_projects import read_setting
from mrfoundry.app.riser_proposal_panel import RiserProposalPanel
from mrfoundry.app.riser_proposal_rows import ProposedPlaces
from mrfoundry.app.window_geometry import WINDOW_STATE_SETTINGS_KEY
from mrfoundry.core.risers import RiserPlacement
from mrfoundry.core.units import m_to_mm
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow import (
    TOO_COARSE_GRID_REASON,
    FeedingZoneAnalysis,
    ProposedRiser,
    RiserInputs,
    RiserProposals,
    StageReporter,
    overlapping_risers,
    place_risers,
    propose_risers,
    risers_below_the_top,
)

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

__all__ = [
    "JOB_PROPOSE_RISERS",
    "ProposalRequest",
    "RiserProposalState",
    "add_riser_proposal_panel",
    "place_panel_after_restore",
    "propose",
    "retranslate_riser_proposals",
    "show_riser_proposals",
    "take_chosen",
    "update_riser_proposals",
    "zones_changed",
]

_log = logging.getLogger(__name__)

JOB_PROPOSE_RISERS: Final = "propose_risers"
"""Panel "Riser proposals" > Propose risers; nothing is stored."""

_SAME_LENGTH_REL_TOL: Final = 1e-9
"""Two lengths closer than this are the same one; numerical, not a physical constant."""


@dataclass(frozen=True, eq=False)
class ProposalRequest:
    """What the proposals depend on."""

    analysis: FeedingZoneAnalysis
    inputs: RiserInputs
    mold_top: MoldOrientation | None
    """Without one, no places are looked for."""

    def is_same(self, other: ProposalRequest | None) -> bool:
        return (
            other is not None
            and self.analysis is other.analysis
            and self.inputs == other.inputs
            and self.mold_top == other.mold_top
        )


@dataclass(frozen=True, eq=False)
class _Result:
    """What the background job gives."""

    proposals: RiserProposals
    places: ProposedPlaces | None


@dataclass(frozen=True, eq=False)
class _TakenRiser:
    """A riser of the list and the proposal it came from."""

    form: QWidget
    proposal: ProposedRiser


@dataclass
class RiserProposalState:
    """What the window remembers about the proposals besides the panel."""

    shown: ProposalRequest | None = None
    """The request of the proposals in the panel."""
    refusal: str = ""
    """Why no riser may be sized from the zones shown, or an empty text."""
    taken: list[_TakenRiser] = field(default_factory=list)
    reopen: bool = False
    """Whether the panel was closed only because the zones were gone for a moment."""


def add_riser_proposal_panel(window: MainWindow) -> None:
    """Create the panel, hidden, as a tab beside the panel Feeding zones, and its action.

    The panels Feeding zones and Risers must be there.
    """
    panel = RiserProposalPanel(window)
    panel.decimal_point = window.decimal_point
    panel.route_warning_lines = window.feeding_zone_panel.route_warning_lines
    window.riser_proposal_panel = panel
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, panel)
    panel.hide()
    window.tabifyDockWidget(window.feeding_zone_panel, panel)
    window.propose_risers_action = QAction(window)
    window.propose_risers_action.triggered.connect(
        lambda _checked=False: show_riser_proposals(window)
    )
    panel.inputs_changed.connect(lambda: update_riser_proposals(window))
    panel.proposals_requested.connect(lambda: propose(window))
    panel.take_requested.connect(lambda: take_chosen(window))
    panel.zone_selected.connect(window._on_zone_selected)
    # Deleting a riser of the list changes what is drawn.
    window.riser_panel.drawing_changed.connect(lambda: _show_taken(window))


def place_panel_after_restore(window: MainWindow, settings: QSettings) -> None:
    """Make the panel a tab again when the restored dock layout is older than the panel."""
    stored = read_setting(settings, WINDOW_STATE_SETTINGS_KEY)
    if not isinstance(stored, QByteArray):
        return
    # Qt writes the object name of every panel into the layout, in UTF-16.
    if window.riser_proposal_panel.objectName().encode("utf-16-be") not in stored.data():
        window.tabifyDockWidget(window.feeding_zone_panel, window.riser_proposal_panel)


def retranslate_riser_proposals(window: MainWindow) -> None:
    """Set the texts of the action, and the reason in the panel, in the current language."""
    window.propose_risers_action.setText(
        QCoreApplication.translate("MainWindow", "&Propose risers")
    )
    window.propose_risers_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Propose risers for the feeding zones shown (available after Find hot spots); nothing "
            "is saved in the project",
        )
    )
    window._riser_proposals.refusal = _refusal(window)
    update_riser_proposals(window)


def show_riser_proposals(window: MainWindow) -> None:
    """Show the panel in front of the panel Feeding zones."""
    window.riser_proposal_panel.show()
    window.riser_proposal_panel.raise_()


# -- state -----------------------------------------------------------------------------


def _request(window: MainWindow) -> ProposalRequest | None:
    analysis, inputs = window.feeding_zone_panel.analysis, window.riser_proposal_panel.inputs()
    if analysis is None or inputs is None:
        return None
    return ProposalRequest(analysis, inputs, window.mold_orientation)


def _refusal(window: MainWindow) -> str:
    """Why no riser may be sized from the zones shown, or an empty text."""
    shown, imported, loaded = window._shown, window._import_result, window._loaded_project
    if window.feeding_zone_panel.analysis is None or shown is None or shown.record is None:
        return ""
    record = shown.record
    if imported is None or record.input_model.sha256 != imported.sha256:
        return QCoreApplication.translate(
            "MainWindow",
            "No riser is sized from these zones: the analysis was made from another model. Run "
            "the analysis again.",
        )
    if loaded is not None and record in loaded.project.analyses:
        try:
            _current_analysis(loaded, imported, loaded.project.analyses.index(record) + 1)
        except ValueError:
            pass
        else:
            return ""
    if newer_analysis_version(record) is not None:
        return QCoreApplication.translate(
            "MainWindow",
            "No riser is sized from these zones: the analysis was made by a newer version of "
            "mrFOUNDRY. Update mrFOUNDRY.",
        )
    if analyzed_in_another_size(record, imported) is not None:
        return QCoreApplication.translate(
            "MainWindow",
            "No riser is sized from these zones: the analysis was made from the model in another "
            "size. Run the analysis again.",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "No riser is sized from these zones: the analysis was made by an older method, or it is "
        "not in the project. Run the analysis again.",
    )


def _missing_text(window: MainWindow) -> str:
    """What has to be done before the proposals, or an empty text."""
    if window.feeding_zone_panel.analysis is None:
        return QCoreApplication.translate(
            "MainWindow", "To propose risers, use Analysis > Find hot spots first."
        )
    if window._riser_proposals.refusal:
        return window._riser_proposals.refusal
    if window.riser_proposal_panel.inputs() is None:
        return QCoreApplication.translate(
            "MainWindow",
            "To propose risers, fill in the fields: what is missing or wrong is named below each.",
        )
    return ""


def zones_changed(window: MainWindow) -> None:
    """Follow the panel Feeding zones, which shows other zones now or none."""
    state, panel = window._riser_proposals, window.riser_proposal_panel
    state.refusal = _refusal(window)
    if window.feeding_zone_panel.analysis is None:
        state.reopen = state.reopen or not panel.isHidden()
        panel.hide()
    elif state.reopen:
        state.reopen = False
        panel.show()
        window.feeding_zone_panel.raise_()  # the new zones come first
    update_riser_proposals(window)


def update_riser_proposals(window: MainWindow) -> None:
    """Bring the panel and its action in line with the zones, inputs, mold top and running job.

    Proposals for other zones, other inputs or another mold top are removed.
    """
    if window._closed:
        return
    state, panel = window._riser_proposals, window.riser_proposal_panel
    if state.shown is not None and (state.refusal or not state.shown.is_same(_request(window))):
        state.shown = None
        panel.set_proposals(None, outdated=True)
    missing = _missing_text(window)
    panel.set_state(
        can_propose=not missing and not window.is_busy,
        can_take=not main_window_gating.is_loading(window),
        reason=missing,
    )
    window.propose_risers_action.setEnabled(window.feeding_zone_panel.analysis is not None)


# -- the proposals -----------------------------------------------------------------------


def _run(request: ProposalRequest, mesh: SurfaceMesh, _report_stage: StageReporter) -> _Result:
    """The background job: it gets everything as arguments and does not touch the window."""
    proposals = propose_risers(request.analysis, request.inputs)
    if request.mold_top is None:
        return _Result(proposals, None)
    places = place_risers(request.analysis, mesh, proposals, request.mold_top)
    return _Result(
        proposals,
        ProposedPlaces(
            by_zone=places,
            overlaps=overlapping_risers(proposals, places),
            below_the_top=risers_below_the_top(proposals, places, mesh),
        ),
    )


def propose(window: MainWindow) -> bool:
    """Propose the risers for the zones shown and find their places, in the background.

    Nothing is stored.

    Returns whether the job started: ``False`` while another job runs, without zones or with zones
    of an analysis that is not current, and while an input is missing or wrong.
    """
    window.parting_plane_panel.commit_pending_input()
    window._riser_proposals.refusal = _refusal(window)
    update_riser_proposals(window)
    request, mesh = _request(window), window._surface_mesh
    if window.is_busy or request is None or mesh is None or window._riser_proposals.refusal:
        return False
    return window._start_job(
        JOB_PROPOSE_RISERS,
        partial(_run, request, mesh),
        on_success=partial(_on_succeeded, window, request),
        on_failure=partial(_on_failed, window),
    )


def _on_succeeded(window: MainWindow, request: ProposalRequest, result: object) -> None:
    assert isinstance(result, _Result)
    state, panel = window._riser_proposals, window.riser_proposal_panel
    # The inputs can be edited while the job runs: proposals for the old ones are not shown, nor
    # are places for another mold top.
    if state.refusal or not request.is_same(_request(window)):
        state.shown = None
        panel.set_proposals(None, outdated=True)
        return
    state.shown = request
    panel.set_proposals(result.proposals, result.places)
    _show_taken(window)
    window._job_done_message = QCoreApplication.translate(
        "MainWindow", "Risers proposed: {count}, without a size: {without}."
    ).format(
        count=len(result.proposals.risers),
        without=sum(riser.riser is None for riser in result.proposals.risers),
    )


def _on_failed(window: MainWindow, error: BaseException) -> None:
    log_error(_log, "proposing risers", error)
    window._riser_proposals.shown = None
    window.riser_proposal_panel.set_proposals(None)
    if TOO_COARSE_GRID_REASON in str(error):
        reason = window.riser_proposal_panel.too_coarse_grid_text()
    elif isinstance(error, ValueError):
        reason = QCoreApplication.translate(
            "MainWindow",
            "The calculation refused a value: no zone has a modulus, or an input is far too large "
            "or too small. See the details.",
        )
    else:
        reason = describe_error(error)
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Riser proposals failed"),
        QCoreApplication.translate(
            "MainWindow", "The risers could not be proposed:\n{reason}"
        ).format(reason=reason),
        error,
    )


# -- the list of the risers --------------------------------------------------------------


def _is_same_riser(first: ProposedRiser, second: ProposedRiser) -> bool:
    """Whether both are the same riser on the same hot spot, also from two calculations."""
    return first.position_m == second.position_m and first.riser == second.riser


def _show_taken(window: MainWindow) -> None:
    """Tell the panel which of its risers are in the list."""
    if window._closed:
        return
    state, proposals = window._riser_proposals, window.riser_proposal_panel.proposals
    forms = window.riser_panel.forms
    state.taken = [taken for taken in state.taken if any(form is taken.form for form in forms)]
    risers = () if proposals is None else proposals.risers
    zones = {
        riser.zone
        for riser in risers
        if any(_is_same_riser(riser, taken.proposal) for taken in state.taken)
    }
    known = [taken.form for taken in state.taken]
    others = [form for form in forms if not any(form is taken for taken in known)]
    for riser in risers:
        size = riser.riser
        if riser.zone in zones or size is None:
            continue
        for index, form in enumerate(others):
            if _has_size(form.body_d.value, size.diameter_m) and _has_size(
                form.body_h.value, size.height_m
            ):
                zones.add(riser.zone)
                del others[index]  # one riser of the list stands for one proposal
                break
    window.riser_proposal_panel.set_taken(
        zones,
        other_size=(
            riser.zone
            for riser in risers
            if any(riser.position_m == taken.proposal.position_m for taken in state.taken)
        ),
    )


def _has_size(entered_mm: float | None, length_m: float) -> bool:
    """Whether a field holds ``length_m``, but for the digits that a file or a field drops."""
    return entered_mm is not None and math.isclose(
        entered_mm, m_to_mm(length_m), rel_tol=_SAME_LENGTH_REL_TOL
    )


def take_chosen(window: MainWindow) -> int:
    """Add the chosen risers to the panel Risers and show it; return how many were added.

    Nothing in the list is replaced, moved or removed. A riser gets a free id, its size and, when it
    has a place, its base point and axis. The rest is for the user: the program does not know the
    kind, and the hot spot of a riser without a place lies inside the metal and is no base point.
    """
    state = window._riser_proposals
    state.refusal = _refusal(window)
    update_riser_proposals(window)
    _show_taken(window)  # the list may be another one that draws the same
    chosen = window.riser_proposal_panel.chosen_risers()
    if not chosen or main_window_gating.is_loading(window):
        return 0
    places = window.riser_proposal_panel.places
    risers = [
        (riser.riser.diameter_m, riser.riser.height_m, _placement(places, riser.zone))
        for riser in chosen
        if riser.riser is not None
    ]
    main_window_risers.show_risers(window)
    forms = window.riser_panel.add_sized_risers(risers)
    state.taken += [_TakenRiser(*pair) for pair in zip(forms, chosen, strict=True)]
    _show_taken(window)
    without = sum(placement is None for _diameter_m, _height_m, placement in risers)
    if places is None:
        text = QCoreApplication.translate(
            "MainWindow",
            "Added to the panel Risers: {count}. Choose the kind and place each riser on the "
            "casting there.",
        )
    elif without:
        text = QCoreApplication.translate(
            "MainWindow",
            "Added to the panel Risers: {count}, without a place: {without}. Choose the kind "
            "there, and place those without a place on the casting.",
        )
    else:
        text = QCoreApplication.translate(
            "MainWindow",
            "Added to the panel Risers, at their places on the casting: {count}. Choose the kind "
            "there.",
        )
    window.statusBar().showMessage(text.format(count=len(forms), without=without))
    return len(forms)


def _placement(places: ProposedPlaces | None, zone: int) -> RiserPlacement | None:
    place = None if places is None else places.place(zone)
    return None if place is None else place.placement
