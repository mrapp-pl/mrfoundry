"""The values of the foundry profile in the gating input panel (ADR 0016, ADR 0017).

:class:`ProfilePicker` shows, above the fields of each input that a profile can give, a list of the
values that :func:`~mrfoundry.app.gating_profile_offers.gating_offers` finds for what is entered so
far. The engineer chooses one and presses a button; only that fills fields. The panel shows nothing
of this without a profile, except that there is none.

What stands next to the fields
------------------------------

Which value is "in the fields" is not remembered but compared: the numbers and the source keys of a
candidate stand there, perhaps with keys that the user added. So it also holds for a loaded file,
and it ends with the first change. While it holds, all warnings of the profile for the value stand
there, because the calculation does not repeat them. They follow the inputs: with another mass the
same value may get another warning. When the fields name a foundry profile as the source and no
candidate stands in them, the panel says so.

The mold type
-------------

A profile can state a value for one of its mold types. :class:`MoldTypeBox` lets the engineer choose
one, which only selects the values that are offered: it is no input, so it is not in a file and does
not count as a change. It lists the mold types that fit the kind of mold. A choice that is no longer
in the list, or that was made in another profile, is cleared, and the box says so.

A changed number
----------------

A source key of a profile must not stay next to a number that is not the profile's. The picker
remembers the numbers that a key came with (:class:`_KeptKeys`), from a picked value, a loaded file
or fields in which it recognizes a value of the profile, and takes the key out of its field when the
user changes one of them. Any other key that the user typed is left alone: it may be typed before
its number.

The keyboard focus
------------------

A list, a button or a text that goes away with its value would pass the focus on to the next field,
where Qt selects the number and the next key replaces it. :class:`_Box` gives the focus to the text
above the box first: no key changes anything there, and Tab goes on from there.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

from mrfoundry.app.gating_profile_offers import (
    GatingOffers,
    KnownInputs,
    Offer,
    OfferedValue,
    gating_offers,
    known_masses_kg,
    mold_types,
)
from mrfoundry.app.gating_profile_values import (
    FilterCriteria,
    LeftOut,
    LeftOutReason,
    ProfileCandidate,
)
from mrfoundry.app.number_text import localize_number
from mrfoundry.app.side_panel import WrapAnywhereLabel
from mrfoundry.core.constants import Confidence
from mrfoundry.core.profile import MassRange, MoldClass, MoldRecord, Profile, SystemType
from mrfoundry.core.units import format_significant
from mrfoundry.workflow import (
    ChartPourTime,
    GatingRatioInput,
    LossCoefficientInput,
    PourTimeMethod,
    SqrtMassPourTime,
    VelocityLimitInput,
)

if TYPE_CHECKING:
    from mrfoundry.app.gating_input_panel import GatingInputPanel
    from mrfoundry.app.input_entries import SourceEntry

__all__ = ["MoldTypeBox", "OfferBox", "ProfilePicker"]

_PROFILE_KEY_PREFIX: Final = "profile:"
"""How :func:`mrfoundry.core.profile.profile_source_key` starts the key of a profile entry."""
_MIN_LIST_CHARS: Final = 24
"""Characters the list has room for; the text below it holds the whole name."""
_MASS_DIGITS: Final = 4
_VALUE_DIGITS: Final = 15
"""As in the fields of the panel, so that the list and a filled field show the same number."""


class _List(QComboBox):
    """List that does not widen the panel and that the mouse wheel, which scrolls it, ignores."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(_MIN_LIST_CHARS)

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class _Box(QWidget):
    """Part of the panel that hides its widgets without their focus going to an input field."""

    def __init__(self, parent: QWidget, text_above: Callable[[], QLabel]) -> None:
        super().__init__(parent)
        self._text_above = text_above
        """Returns the label above the box, which is never hidden."""
        self.list = _List(self)
        self.list.addItem("")  # stands for no choice

    def show_if(self, shown: bool, *widgets: QWidget) -> None:
        """Show or hide ``widgets``, which are the box itself or in it."""
        if not shown:
            self._take_focus_from(*widgets)
        for widget in widgets:
            widget.setVisible(shown)

    def _take_focus_from(self, *widgets: QWidget) -> None:
        """Give the focus to the text above the box if it is in one of ``widgets``."""
        # Not hasFocus(), which also needs the window to be active.
        focused = self.window().focusWidget()
        if focused is not None and any(
            widget is focused or widget.isAncestorOf(focused) for widget in widgets
        ):
            text = self._text_above()
            if text.focusPolicy() == Qt.FocusPolicy.NoFocus:
                text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # or setTabOrder() ignores it
            text.installEventFilter(self)
            text.setFocus()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Let Tab go on from the text above the box to what stands below it."""
        if event.type() == QEvent.Type.KeyPress and cast(QKeyEvent, event).key() in (
            Qt.Key.Key_Tab,
            Qt.Key.Key_Backtab,
        ):
            # Only now: the panel puts its fields in order again when a row comes or goes, and
            # leaves out the texts that are no Tab stop.
            before = self.list.previousInFocusChain()
            while before is not None and before.focusPolicy() == Qt.FocusPolicy.NoFocus:
                before = before.previousInFocusChain()  # setTabOrder() ignores this one, too
            if before is not None and before is not watched:
                QWidget.setTabOrder(before, cast(QWidget, watched))
        return super().eventFilter(watched, event)


class MoldTypeBox(_Box):
    """The mold types of the profile, of which the engineer can choose one."""

    chosen_by_user = Signal()
    """The choice in the list changed, other than by :meth:`set_mold_types` or :meth:`forget`."""

    def __init__(
        self, parent: QWidget, wrap_width_px: int, text_above: Callable[[], QLabel]
    ) -> None:
        super().__init__(parent, text_above)
        self._records: tuple[MoldRecord, ...] = ()
        self._cleared = ""
        """The mold type whose choice was cleared, until the user makes another choice."""
        self.label = QLabel(self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setBuddy(self.list)
        self.text_label = WrapAnywhereLabel(self)
        self.text_label.wrap_width_px = wrap_width_px
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.label, self.list, self.text_label):
            layout.addWidget(widget)
        self.list.currentIndexChanged.connect(self._on_chosen)

    @property
    def _record(self) -> MoldRecord | None:
        index = self.list.currentIndex()
        return self._records[index - 1] if index > 0 else None

    @property
    def chosen(self) -> str | None:
        """The id of the chosen mold type."""
        return None if self._record is None else self._record.id

    def choose(self, mold_type: str | None) -> None:
        """Choose ``mold_type`` in the list, as the user does; none if it is not in the list."""
        self.list.setCurrentIndex(self._index(mold_type))

    def _index(self, mold_type: str | None) -> int:
        ids = [record.id for record in self._records]
        return 1 + ids.index(mold_type) if mold_type in ids else 0

    def forget(self) -> None:
        """Choose none, and do not say that a choice was cleared."""
        blocked = self.list.blockSignals(True)
        self.list.setCurrentIndex(0)
        self.list.blockSignals(blocked)
        self._cleared = ""

    def set_mold_types(self, records: tuple[MoldRecord, ...], *, keep_choice: bool) -> None:
        """List ``records``, keeping the choice if it is one of them and ``keep_choice``."""
        chosen = self.chosen
        kept = chosen if keep_choice else None
        self._records = records
        items = [self.tr("(not chosen)"), *(record.id for record in records)]
        blocked = self.list.blockSignals(True)
        if items != [self.list.itemText(index) for index in range(self.list.count())]:
            self.list.clear()
            self.list.addItems(items)
        self.list.setCurrentIndex(self._index(kept))
        self.list.blockSignals(blocked)
        if chosen is not None and self.chosen is None:
            self._cleared = chosen
        elif not keep_choice:
            self._cleared = ""  # that was in a profile before the last one
        self.label.setText(self.tr("Mold type of the profile"))
        self.list.setAccessibleName(self.label.text())
        self.show_if(bool(records), self.label, self.list)
        text = self.text()
        self.text_label.set_full_text(text)
        self.list.setAccessibleDescription(text)
        self.show_if(bool(text), self)

    def _on_chosen(self) -> None:
        self._cleared = ""
        self.chosen_by_user.emit()

    def text(self) -> str:
        """Return what to know about the choice, one paragraph for each thing."""
        paragraphs = []
        if self._cleared:
            paragraphs.append(
                self.tr(
                    "The choice of the mold type {mold_type} was cleared, because it did not "
                    "belong to the loaded profile or did not fit the kind of mold."
                ).format(mold_type=self._cleared)
            )
        if self._record is not None:
            paragraphs.append(self._record.description)
        if self._records:
            paragraphs.append(
                self.tr(
                    "The mold type only selects which values are offered. It is not an input of "
                    "the calculation and is not saved in the file."
                )
            )
        return "\n\n".join(paragraphs)


class OfferBox(_Box):
    """The values that the profile offers for one input: a list, a button and what to know."""

    picked = Signal(object)
    """The user pressed the button: the :class:`ProfileCandidate` to fill in."""

    def __init__(
        self, parent: QWidget, wrap_width_px: int, text_above: Callable[[], QLabel]
    ) -> None:
        super().__init__(parent, text_above)
        self.offer: Offer[OfferedValue] = Offer()
        self.keys_removed = False
        """Whether a hand-made change has just taken the profile's key away."""
        self._in_fields: ProfileCandidate[OfferedValue] | None = None
        self._in_part = False
        self._names_profile = False
        self._decimal_point: str = "."
        self.heading = QLabel(self)
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
        self.heading.setBuddy(self.list)
        self.button = QPushButton(self)
        self.text_label = WrapAnywhereLabel(self)
        self.text_label.wrap_width_px = wrap_width_px
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.heading, self.list, self.button, self.text_label):
            layout.addWidget(widget)
        self.list.currentIndexChanged.connect(self._show_state)
        self.button.clicked.connect(self._pick)

    @property
    def chosen(self) -> ProfileCandidate[OfferedValue] | None:
        """The value chosen in the list, which need not be in the fields."""
        index = self.list.currentIndex()
        return self.offer.candidates[index - 1] if index > 0 else None

    def choose(self, candidate_id: str | None) -> None:
        """Choose the value ``candidate_id`` in the list, or none if it is not offered."""
        ids = [candidate.id for candidate in self.offer.candidates]
        self.list.setCurrentIndex(1 + ids.index(candidate_id) if candidate_id in ids else 0)

    def _pick(self) -> None:
        if self.chosen is not None:
            self.picked.emit(self.chosen)

    def set_state(
        self,
        offer: Offer[OfferedValue],
        in_fields: ProfileCandidate[OfferedValue] | None,
        *,
        in_part: bool,
        names_profile: bool,
        input_name: str,
        decimal_point: str,
    ) -> None:
        """Show ``offer``, keeping the choice in the list if it is still offered.

        Args:
            offer: What the profile offers.
            in_fields: The candidate that the fields hold, if any.
            in_part: Whether they hold only one of its two numbers, which a filter has.
            names_profile: Whether a source key in the fields is that of a foundry profile.
            input_name: What the values are for, translated.
            decimal_point: Decimal separator of the UI language.
        """
        chosen = self.chosen
        self.offer, self._in_fields, self._names_profile = offer, in_fields, names_profile
        self._in_part, self._decimal_point = in_part, decimal_point
        items = [self.tr("(not chosen)"), *map(self._item_text, offer.candidates)]
        if items != [self.list.itemText(index) for index in range(self.list.count())]:
            blocked = self.list.blockSignals(True)
            self.list.clear()
            self.list.addItems(items)
            self.list.blockSignals(blocked)
        blocked = self.list.blockSignals(True)
        self.choose(None if chosen is None else chosen.id)
        self.list.blockSignals(blocked)
        self.heading.setText(self.tr("From the foundry profile"))
        self.list.setAccessibleName(f"{input_name}: {self.heading.text()}")
        self.button.setText(self.tr("Use this value"))
        self.button.setAccessibleName(f"{input_name}: {self.button.text()}")
        self.show_if(bool(offer.candidates), self.heading, self.list, self.button)
        self._show_state()

    def _show_state(self) -> None:
        # Enabled also for the value in the fields, so that the button keeps the focus after its
        # own click. Qt passes the focus of a disabled button on, as that of a hidden one.
        if self.chosen is None:
            self._take_focus_from(self.button)
        self.button.setEnabled(self.chosen is not None)
        text = self.text()
        self.text_label.set_full_text(text)
        self.show_if(bool(text), self.text_label)
        self.list.setAccessibleDescription(text)

    # -- texts -------------------------------------------------------------------------

    def text(self) -> str:
        """Return what to know about the values, one paragraph for each thing."""
        paragraphs = []
        chosen, in_fields = self.chosen, self._in_fields
        if self.keys_removed:
            paragraphs.append(
                self.tr(
                    "The value was changed by hand, so the source key of the profile was removed."
                )
            )
        if in_fields is not None:
            value = self._item_text(in_fields)
            paragraphs.append(
                self.tr("Only one number of it is in the fields: {value}").format(value=value)
                if self._in_part
                else self.tr("In the fields: {value}").format(value=value)
            )
            paragraphs.append(self._details(in_fields))
        elif self._names_profile:
            paragraphs.append(
                self.tr(
                    "The source key in the fields names a foundry profile, but the loaded profile "
                    "does not offer this value for the present inputs and mold type. Check whether "
                    "it still holds."
                )
            )
        if chosen is not None and (in_fields is None or chosen.id != in_fields.id):
            paragraphs.append(
                self.tr("Chosen, not in the fields: {value}").format(value=self._item_text(chosen))
            )
            paragraphs.append(self._details(chosen))
        if any(isinstance(c.value, VelocityLimitInput) for c in self.offer.candidates):
            paragraphs.append(
                self.tr(
                    "The profile does not say which of its velocities is the limit for the "
                    "ingates: every parameter in m/s is listed. Pick one only if it is this limit."
                )
            )
        if not self.offer.candidates:
            paragraphs.append(
                self.tr("The foundry profile has no value here that fits the present inputs.")
            )
        if self.offer.left_out:
            lines = [self.tr("Not offered:")]
            lines += [f"• {self._left_out_text(item)}" for item in self.offer.left_out]
            paragraphs.append("\n".join(lines))
            paragraphs += self._mass_hints()
        if self.offer.for_mold_type:
            paragraphs.append(
                self.tr(
                    "Not offered, because the profile states it for one of its mold types that is "
                    "not chosen: {entries}"
                ).format(entries=", ".join(self.offer.for_mold_type))
            )
        return "\n\n".join(paragraphs)

    def _left_out_text(self, item: LeftOut) -> str:
        """Why one entry is not offered."""
        if item.mass_range_kg is not None:
            text = {
                "casting": self.tr(
                    "{entry}: holds for a casting mass {range}, and the casting mass is not known "
                    "yet."
                ),
                "gross_poured": self.tr(
                    "{entry}: holds for a gross poured mass {range}, and the gross poured mass is "
                    "not known yet."
                ),
                None: self.tr(
                    "{entry}: holds for a mass {range}. The profile does not say whether this is "
                    "the casting mass or the gross poured mass, and not both are known yet."
                ),
            }[item.mass_basis]
            return text.format(entry=item.entry_id, range=self._range_text(item.mass_range_kg))
        if item.entry_id is None:
            return self.tr(
                "The profile cannot be asked with the present inputs. Technical details, in "
                "English: {details}"
            ).format(details=item.message)
        if item.reason is LeftOutReason.NOT_AN_INPUT:
            text = self.tr(
                "{entry}: the calculation cannot take it. Technical details, in English: {details}"
            )
        else:
            text = self.tr(
                "{entry}: the profile does not give it in a way that can be used here. Technical "
                "details, in English: {details}"
            )
        return text.format(entry=item.entry_id, details=item.message)

    def _range_text(self, masses: MassRange) -> str:
        if math.isinf(masses.max):
            return self.tr("of {min} kg or more").format(min=self._number(masses.min))
        return self.tr("from {min} kg to less than {max} kg").format(
            min=self._number(masses.min), max=self._number(masses.max)
        )

    def _mass_hints(self) -> Iterable[str]:
        """What to enter for the masses that the entries left out need."""
        missing = {
            item.mass_basis for item in self.offer.left_out if item.mass_range_kg is not None
        }
        if missing:
            yield self.tr(
                "The casting mass needs a casting model with a reliable volume and the density of "
                "the solid metal."
            )
        if missing - {"casting"}:
            yield self.tr(
                "The gross poured mass needs the casting mass, the mass of the gating system and "
                "the volume of every riser."
            )

    def _details(self, candidate: ProfileCandidate[OfferedValue]) -> str:
        confidence = {
            Confidence.HIGH: self.tr("high"),
            Confidence.MEDIUM: self.tr("medium"),
            Confidence.LOW: self.tr("low"),
        }[candidate.confidence]
        lines = [
            candidate.description,
            self.tr("Confidence: {confidence}").format(confidence=confidence),
        ]
        if candidate.warnings:
            lines.append(self.tr("Warnings of the profile:"))
            lines += [f"• {warning.message}" for warning in candidate.warnings]
        else:
            lines.append(self.tr("The profile gives no warning for it."))
        return "\n".join(lines)

    def _item_text(self, candidate: ProfileCandidate[OfferedValue]) -> str:
        """The value and the id of its entry, which tells it from every other one."""
        entry = candidate.id.rpartition("#")[2]
        return f"{self._value_text(candidate.value)} ({entry})"

    def _value_text(self, value: OfferedValue) -> str:
        match value:
            case LossCoefficientInput():
                return self._number(value.value)
            case SqrtMassPourTime():
                return f"{self._number(value.coefficient_s_per_sqrt_kg.value)} s/√kg"
            case ChartPourTime():
                return self.tr("chart, {count} points").format(count=len(value.chart.x))
            case GatingRatioInput():
                return " : ".join(map(self._number, value.ratio))
            case VelocityLimitInput():
                return f"{self._number(value.velocity_limit_m_per_s.value)} m/s"
            case FilterCriteria():
                parts = []
                if value.capacity_kg_per_m2 is not None:
                    parts.append(f"{self._number(value.capacity_kg_per_m2.value)} kg/m²")
                if value.filter_to_choke_ratio is not None:
                    parts.append(f"{self._number(value.filter_to_choke_ratio.value)} : 1")
                return ", ".join(parts)

    def _number(self, value: float) -> str:
        return localize_number(format_significant(value, _VALUE_DIGITS), self._decimal_point)


@dataclass(frozen=True)
class _KeptKeys:
    """Source keys with the numbers they came with."""

    keys: tuple[str, ...]
    numbers: tuple[object, ...]


class ProfilePicker:
    """Connects the offers of a profile with the fields of a :class:`GatingInputPanel`.

    The panel creates the boxes with :meth:`add_mold_type_box` and :meth:`add_box` while it builds
    itself. It calls :meth:`drop_changed_keys` after a change by the user, :meth:`keep_loaded_keys`
    after it loaded a file, :meth:`forget` when it empties the fields, and :meth:`refresh` whenever
    it refreshes.
    """

    def __init__(self, panel: GatingInputPanel, wrap_width_px: int) -> None:
        self._panel = panel
        self._wrap_width_px = wrap_width_px
        self._profile: Profile | None = None
        self._alloy_id: str | None = None
        self._casting_volume_m3: float | None = None
        self._asked: tuple[Profile, KnownInputs] | None = None
        self._offers = GatingOffers()
        self._kept: dict[SourceEntry, _KeptKeys] = {}
        self._boxes: list[OfferBox] = []
        self._mold_types_of: str | None = None
        """The id of the profile that the listed mold types are from."""

    def add_mold_type_box(self, body: QWidget) -> MoldTypeBox:
        """Create the list of the mold types."""
        self._mold_type_box = MoldTypeBox(
            body, self._wrap_width_px, lambda: self._panel.profile_label
        )
        self._mold_type_box.hide()
        return self._mold_type_box

    def add_box(self, body: QWidget) -> OfferBox:
        """Create the box of the next input."""
        box = OfferBox(body, self._wrap_width_px, lambda: self._heading_of(box))
        box.hide()
        box.picked.connect(lambda candidate: self._take(box, candidate))
        self._boxes.append(box)
        return box

    def _heading_of(self, box: OfferBox) -> QLabel:
        """The heading of the input that ``box`` offers values for."""
        panel = self._panel
        return {
            panel.loss_offer: panel.loss_heading,
            panel.pour_time_offer: panel.pour_time_heading,
            panel.ratio_offer: panel.ratio_heading,
            panel.velocity_offer: panel.velocity_heading,
            panel.filter_offer: panel.filters_heading,
        }[box]

    def set_source(
        self, profile: Profile | None, alloy_id: str | None, casting_volume_m3: float | None
    ) -> bool:
        """Take the loaded profile and what the project knows; return whether anything changed."""
        if (
            profile is self._profile
            and alloy_id == self._alloy_id
            and casting_volume_m3 == self._casting_volume_m3
        ):
            return False
        self._profile, self._alloy_id = profile, alloy_id
        self._casting_volume_m3 = casting_volume_m3
        return True

    # -- state -------------------------------------------------------------------------

    def refresh(self) -> None:
        """Look the values up again if something they depend on changed, and show them."""
        panel, profile = self._panel, self._profile
        self._refresh_mold_types()  # before the values are looked up for the one that is chosen
        for box in self._boxes:
            box.show_if(profile is not None and not self._offers_problem(), box)
        if profile is None:
            return
        offers = self._offers
        for box, offer, sources in (
            (panel.loss_offer, offers.loss_coefficient, (panel.loss.source,)),
            (panel.pour_time_offer, offers.pour_time, self._pour_time_sources()),
            (panel.ratio_offer, offers.gating_ratio, (panel.ratio_source,)),
            (panel.velocity_offer, offers.velocity_limit, (panel.velocity_limit.source,)),
            (
                panel.filter_offer,
                offers.filters,
                (panel.filter_capacity.source, panel.filter_ratio.source)
                if panel.filters_check.isChecked()
                else (),
            ),
        ):
            shown = cast(Offer[OfferedValue], offer)
            in_fields = None
            held: dict[SourceEntry, tuple[str, ...]] = {}
            for candidate in shown.candidates:
                held = self._held_sources(candidate.value) or {}
                if held:
                    in_fields = candidate
                    break
            numbers = self._numbers()
            for source, keys in held.items():
                self._kept[source] = _KeptKeys(keys, numbers[source]())
            box.set_state(
                shown,
                in_fields,
                in_part=in_fields is not None and len(held) < _part_count(in_fields.value),
                names_profile=any(map(_profile_keys, sources)),
                input_name=self._heading_of(box).text(),
                decimal_point=panel.decimal_point(),
            )

    def _refresh_mold_types(self) -> None:
        """List the mold types of the profile for the kind of mold; clear a choice of another."""
        box, profile = self._mold_type_box, self._profile
        if profile is None:
            box.forget()  # the panel says that there is no profile
            box.set_mold_types((), keep_choice=False)
            return
        # Another profile can have a mold type of its own with the same id.
        same_profile = profile.id == self._mold_types_of
        self._mold_types_of = profile.id
        box.set_mold_types(mold_types(profile, self._mold()), keep_choice=same_profile)

    def _mold(self) -> MoldClass | None:
        return cast(MoldClass | None, self._panel.mold_class.choice)

    def _offers_problem(self) -> str:
        """Bring the offers up to date; return why the profile cannot be asked, or no text."""
        if self._profile is None:
            return ""
        asked = (self._profile, self.known_inputs())
        if self._asked is None or asked[0] is not self._asked[0] or asked[1] != self._asked[1]:
            self._offers = gating_offers(*asked)
            self._asked = asked
        return self._offers.problem

    def known_inputs(self) -> KnownInputs:
        """What the panel and the project know of the calculation at the moment."""
        panel = self._panel
        entries = (
            panel.density_solid.number,
            panel.gating_mass,
            *(row.volume for row in panel.risers.rows),
        )
        density, gating_mass, *risers = (
            entry.value if entry.value is not None and entry.allowed.holds(entry.value) else None
            for entry in entries
        )
        casting_mass, gross_mass = known_masses_kg(
            casting_volume_m3=self._casting_volume_m3,
            density_solid_kg_per_m3=density,
            riser_volumes_m3=risers,
            gating_mass_kg=gating_mass,
        )
        return KnownInputs(
            alloy_id=self._alloy_id,
            mold=self._mold(),
            mold_type=self._mold_type_box.chosen,
            system=cast(SystemType | None, panel.system_type.choice),
            filter="required" if panel.filters_check.isChecked() else "none",
            casting_mass_kg=casting_mass,
            gross_poured_mass_kg=gross_mass,
        )

    def _pour_time_sources(self) -> tuple[SourceEntry, ...]:
        match self._panel.pour_time_method.choice:
            case PourTimeMethod.SQRT_MASS:
                return (self._panel.coefficient.source,)
            case PourTimeMethod.CHART:
                return (self._panel.chart_source,)
        return ()

    def _numbers(self) -> dict[SourceEntry, Callable[[], tuple[object, ...]]]:
        """For every source field that a profile can fill, the numbers its keys stand for."""
        panel = self._panel
        rows = panel.chart_points.rows
        return {
            panel.loss.source: lambda: (
                panel.loss.number.value,
                panel.loss_min.value,
                panel.loss_max.value,
            ),
            panel.coefficient.source: lambda: (
                panel.coefficient.number.value,
                panel.coefficient_basis.choice,
            ),
            panel.chart_source: lambda: (
                tuple(row.mass.value for row in rows),
                tuple(row.pour_time.value for row in rows),
                panel.chart_basis.choice,
            ),
            panel.ratio_source: lambda: (
                *(entry.value for entry in panel.ratio),
                panel.system_type.choice,
            ),
            panel.velocity_limit.source: lambda: (panel.velocity_limit.number.value,),
            panel.filter_capacity.source: lambda: (panel.filter_capacity.number.value,),
            panel.filter_ratio.source: lambda: (panel.filter_ratio.number.value,),
        }

    def _held_sources(self, value: OfferedValue) -> dict[SourceEntry, tuple[str, ...]] | None:
        """The source fields in use whose numbers and keys are those of ``value``.

        Each with the keys that came with the value; the user may have added others. ``None`` when
        no part of the value is in the fields. Only a filter can be there in part.
        """
        panel, numbers = self._panel, self._numbers()
        method = panel.pour_time_method.choice
        parts: list[tuple[SourceEntry, tuple[str, ...], tuple[object, ...]]] = []
        match value:
            case LossCoefficientInput(valid_range=bounds):
                ends = (None, None) if bounds is None else (bounds.min, bounds.max)
                parts.append((panel.loss.source, value.source_keys, (value.value, *ends)))
            case SqrtMassPourTime(coefficient_s_per_sqrt_kg=coefficient):
                if method == PourTimeMethod.SQRT_MASS:
                    expected = (coefficient.value, value.mass_basis)
                    parts.append((panel.coefficient.source, coefficient.source_keys, expected))
            case ChartPourTime(chart=chart):
                if method == PourTimeMethod.CHART:
                    points = (chart.x, chart.y, value.mass_basis)
                    parts.append((panel.chart_source, value.source_keys, points))
            case GatingRatioInput():
                ratio = (*value.ratio, value.system_type)
                parts.append((panel.ratio_source, value.source_keys, ratio))
            case VelocityLimitInput(velocity_limit_m_per_s=limit):
                parts.append((panel.velocity_limit.source, limit.source_keys, (limit.value,)))
            case FilterCriteria():
                if panel.filters_check.isChecked():
                    for source, criterion in (
                        (panel.filter_capacity.source, value.capacity_kg_per_m2),
                        (panel.filter_ratio.source, value.filter_to_choke_ratio),
                    ):
                        if criterion is not None:
                            parts.append((source, criterion.source_keys, (criterion.value,)))
        held = {
            source: keys
            for source, keys, expected in parts
            if set(keys) <= set(source.keys) and numbers[source]() == expected
        }
        return held or None

    # -- source keys -------------------------------------------------------------------

    def _box_of(self, source: SourceEntry) -> OfferBox:
        panel = self._panel
        return {
            panel.loss.source: panel.loss_offer,
            panel.coefficient.source: panel.pour_time_offer,
            panel.chart_source: panel.pour_time_offer,
            panel.ratio_source: panel.ratio_offer,
            panel.velocity_limit.source: panel.velocity_offer,
            panel.filter_capacity.source: panel.filter_offer,
            panel.filter_ratio.source: panel.filter_offer,
        }[source]

    def drop_changed_keys(self) -> None:
        """Take a key of the profile out of its field when its numbers are other ones now."""
        numbers = self._numbers()
        for source, kept in tuple(self._kept.items()):
            if numbers[source]() == kept.numbers:
                continue
            del self._kept[source]
            left = tuple(key for key in source.keys if key not in kept.keys)
            if left != source.keys:
                source.set_keys(left)
                self._box_of(source).keys_removed = True

    def keep_loaded_keys(self) -> None:
        """Remember the numbers of a loaded file that have a key of a profile."""
        self._forget_values()
        for source, numbers in self._numbers().items():
            keys = _profile_keys(source)
            if keys:
                self._kept[source] = _KeptKeys(keys, numbers())

    def forget(self) -> None:
        """Forget what the keys in the fields came with, and the choices in all lists."""
        self._forget_values()
        self._mold_type_box.forget()

    def _forget_values(self) -> None:
        """As :meth:`forget`, but the mold type stays chosen."""
        self._kept.clear()
        for box in self._boxes:
            box.keys_removed = False
            box.choose(None)

    # -- filling in --------------------------------------------------------------------

    def _take(self, box: OfferBox, candidate: ProfileCandidate[OfferedValue]) -> None:
        """Put the value that the user picked into its fields."""
        filled = self._panel.show_profile_value(candidate.value)
        numbers = self._numbers()
        for source in filled:
            self._kept.pop(source, None)
            if source.keys:
                self._kept[source] = _KeptKeys(source.keys, numbers[source]())
        box.keys_removed = False
        self._panel.profile_value_shown()

    # -- texts -------------------------------------------------------------------------

    def text(self) -> str:
        """Return which profile is loaded and what its values are looked up for."""
        profile = self._profile
        if profile is None:
            return QCoreApplication.translate(
                "ProfilePicker",
                "No foundry profile is loaded, so no value is offered. The status bar says more. "
                "Choose a profile with File > Foundry profile, or enter the values yourself.",
            )
        problem = self._offers_problem()
        name = QCoreApplication.translate(
            "ProfilePicker", "Foundry profile: {name} (r{revision})"
        ).format(name=profile.manifest.name, revision=profile.revision)
        if problem:
            reason = QCoreApplication.translate(
                "ProfilePicker",
                "It offers no value, because it cannot be asked with the alloy of the project and "
                "the present inputs. Technical details, in English: {details}",
            ).format(details=problem)
            return f"{name}\n{reason}"
        return "\n".join((name, *self._known_lines()))

    def _known_lines(self) -> Iterable[str]:
        known = self.known_inputs()
        yield QCoreApplication.translate(
            "ProfilePicker",
            "Its values are offered below, above the fields, for the inputs known so far. Nothing "
            "is filled in until you press the button.",
        )
        if known.alloy_id is None:
            yield QCoreApplication.translate(
                "ProfilePicker",
                "Alloy: not chosen. Values for one alloy or alloy family are missing until you "
                "choose it with Material > Alloy.",
            )
        else:
            yield QCoreApplication.translate("ProfilePicker", "Alloy: {alloy}").format(
                alloy=known.alloy_id
            )
        if known.casting_mass_kg is None:
            yield QCoreApplication.translate("ProfilePicker", "Casting mass: not known yet")
        else:
            yield QCoreApplication.translate("ProfilePicker", "Casting mass: {mass} kg").format(
                mass=self._mass_text(known.casting_mass_kg)
            )
        if known.gross_poured_mass_kg is None:
            yield QCoreApplication.translate("ProfilePicker", "Gross poured mass: not known yet")
        else:
            yield QCoreApplication.translate(
                "ProfilePicker", "Gross poured mass: {mass} kg"
            ).format(mass=self._mass_text(known.gross_poured_mass_kg))

    def _mass_text(self, mass_kg: float) -> str:
        return localize_number(
            format_significant(mass_kg, _MASS_DIGITS), self._panel.decimal_point()
        )


def _part_count(value: OfferedValue) -> int:
    """How many source fields ``value`` fills with a number."""
    if isinstance(value, FilterCriteria):
        return sum(c is not None for c in (value.capacity_kg_per_m2, value.filter_to_choke_ratio))
    return 1


def _profile_keys(source: SourceEntry) -> tuple[str, ...]:
    return tuple(key for key in source.keys if key.startswith(_PROFILE_KEY_PREFIX))
