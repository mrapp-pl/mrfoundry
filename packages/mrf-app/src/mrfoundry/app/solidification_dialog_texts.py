"""The longer texts of the window for a solidification run, in the language of the interface.

:func:`preview_lines` tells what is known before a run, :func:`outcome_lines` what came out of it,
:func:`error_message` why there is no result and :func:`error_detail` the English reason.
:func:`is_about_old_place` tells whether an error goes when another results file is chosen.
:func:`sheet_error_reason` and :func:`sheet_failure_lines` are about the sheet of a run. They stand
next to :mod:`mrfoundry.app.solidification_texts`, which has the lines with the numbers of the
estimate, the progress and the summary, and need no widget.

The warnings, the missing inputs and the reasons of an error come from the workflow in English. A
heading says so. They name the keys of the input file, as ``mrf solidify`` does.

**Units.** The inputs are in SI. A temperature is shown in K and °C and a length in mm, for display
only.
"""

from __future__ import annotations

import contextlib
import errno
import os
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from mrfoundry.app.cli_solidify import (
    _INPUT_DIGITS,
    _KELVIN,
    _RESULT_DIGITS,
    _in_file_words,
    _unique,
)
from mrfoundry.app.error_texts import describe_error, technical_detail
from mrfoundry.app.mesh_numbers import format_quantity
from mrfoundry.app.modulus_text import deviation_percent
from mrfoundry.app.number_text import localize_number
from mrfoundry.app.report_export import (
    PdfFontsMissingError,
    PdfQtMissingError,
    ProjectReplacedError,
)
from mrfoundry.app.solidification_input_file import SolidificationInputFileError
from mrfoundry.app.solidification_job import (
    InputsChangedError,
    ProjectMissingError,
    ResultsFolderMissingError,
    ResultsFolderNotWritableError,
    ResultsNotSavedError,
    SolidificationOutcome,
)
from mrfoundry.app.solidification_preview import (
    ALLOY,
    SAND,
    MaterialValues,
    PreparedValues,
    PropertyValues,
    SolidificationPreview,
    StartTemperature,
    UpDirection,
)
from mrfoundry.app.solidification_rows import estimate_rows, time_cell
from mrfoundry.app.solidification_sheet import SheetFailure
from mrfoundry.app.solidification_texts import estimate_texts, stage_text, summary_texts, time_text
from mrfoundry.core.constants import is_placeholder_key
from mrfoundry.core.materials import UNLOADED_PATH_MESSAGE, MaterialLoadError
from mrfoundry.core.profile import MATERIALS_DIR, ProfileLoadError, ProfileResolutionError
from mrfoundry.core.units import format_significant, k_to_degc, m3_to_cm3, m_to_mm
from mrfoundry.geometry.model_readers import ModelImportError
from mrfoundry.mesh import CellLimitError, NegativeMaterialError, OpenSurfaceError
from mrfoundry.project import AnalysisWarning
from mrfoundry.solid import (
    Convection,
    OuterCondition,
    ResultsFileTooLargeError,
    Side,
    SymmetryPlane,
)
from mrfoundry.workflow import (
    STAGE_RESULTS_FILE,
    BodyRole,
    TemporaryFolderError,
    format_megabytes,
)

__all__ = [
    "error_detail",
    "error_message",
    "is_about_old_place",
    "obstacle_text",
    "outcome_lines",
    "preview_lines",
    "run_stage_text",
    "sheet_error_reason",
    "sheet_failure_lines",
]

_BULLET = "• "

_UNIT_TEXTS = {
    "kg/m3": "kg/m³",
    "J/(kg*K)": "J/(kg·K)",
    "W/(m*K)": "W/(m·K)",
    "W/(m2*K)": "W/(m²·K)",
    "Pa*s": "Pa·s",
}
"""The unit names of the material files that the window writes as its form does. ``mrf solidify``
keeps the names of the files, because a terminal or a log may not show these characters."""

_KNOWN_VALUE_ERRORS = (ModelImportError, OpenSurfaceError, NegativeMaterialError)
"""Kinds of ``ValueError`` about the casting model, for which ``describe_error`` has a text."""


_RESULTS_PLACE = "the results file "
"""Start of the message of every place that ``solidification_job`` refuses for the results file;
the class of the error does not tell them from inputs that cannot be used."""

_MODEL_OF_BODY = "differ from the model of "
"""In the message of a file that is refused because it is the model of a body of the run."""


_BETWEEN_LAYERS = ("in the loaded layers", "the public layer")
"""In the message of an error in a material of the profile that is about the public materials too:
a contact names a material that neither has, or a value must agree with the public one."""


_OUT_OF_SPACE_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT})
"""A full disk, and a used-up disk quota, which is common on a network folder."""


def run_stage_text(stage: str) -> str:
    """The text of a stage of the estimate or the run, also of the one that writes the file."""
    if stage == STAGE_RESULTS_FILE:
        return QCoreApplication.translate("SolidificationDialog", "Writing the results file...")
    return stage_text(stage)


# --- before the run -------------------------------------------------------------------------


def obstacle_text(
    project: Path | None,
    *,
    needs_public_materials: bool,
    blocked: bool,
    modified: bool,
    inputs_modified: bool,
) -> str:
    """Why no estimate and no run can start in a window now, apart from its own job; else empty.

    ``needs_public_materials`` tells that their folder is still to be chosen, ``blocked`` that
    another job runs, ``modified`` that the project has changes that are not in its file, and
    ``inputs_modified`` that the form has such changes of an input file of the window.
    """
    if needs_public_materials:
        return QCoreApplication.translate(
            "SolidificationDialog",
            "This installation has no public materials, on which a foundry profile builds. "
            "Choose their folder first. An empty folder is enough when the profile has every "
            "material of the run.",
        )
    if project is None:
        return QCoreApplication.translate("SolidificationDialog", "Open or create a project first.")
    if blocked:  # first: it can be the save of the changes
        return QCoreApplication.translate(
            "SolidificationDialog", "Please wait until the current operation has finished."
        )
    if modified:
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The project has unsaved changes. The simulation reads the file, so save the "
            "project first.",
        )
    if inputs_modified:
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The inputs in the form have unsaved changes. The simulation reads the file, so "
            "save or discard them first.",
        )
    return ""


def preview_lines(
    preview: SolidificationPreview, decimal_point: str, *, public_is_empty: bool = False
) -> list[str]:
    """What is missing, the estimate, the warnings, the inputs and the materials, in that order.

    ``public_is_empty`` tells that the chosen folder of the public materials has no material file.
    That can be right, so it is only said when inputs are missing.
    """
    estimate = preview.estimate
    public = estimate.request.public_materials
    lines: list[str] = []
    if estimate.missing:
        lines += [
            QCoreApplication.translate(
                "SolidificationDialog", "Missing inputs, in English ({count}):"
            ).format(count=len(estimate.missing)),
            *(
                _BULLET + _missing_text(line, public_chosen=public is not None)
                for line in estimate.missing
            ),
            QCoreApplication.translate(
                "SolidificationDialog",
                "Write the inputs into the input file and the material data into the foundry "
                "profile, then estimate again. No value has a default.",
            ),
        ]
        if estimate.request.profile is None:
            lines.append(
                QCoreApplication.translate("SolidificationDialog", "No foundry profile is chosen.")
            )
        if public is not None:
            text = (
                QCoreApplication.translate(
                    "SolidificationDialog",
                    "The folder {folder}, chosen for the public materials, has no material files.",
                )
                if public_is_empty
                else QCoreApplication.translate(
                    "SolidificationDialog", "The public materials are those of the folder {folder}."
                )
            )
            lines.append(text.format(folder=_folder_name(public)))
        lines.append("")
    if estimate.estimate is not None:
        rows = estimate_rows(estimate.estimate, decimal_point)
        lines += [
            QCoreApplication.translate("SolidificationDialog", "Estimate:"),
            *(
                _BULLET + text
                for text in estimate_texts(
                    rows,
                    may_end_earlier=estimate.stop_when_solid,
                )
            ),
            *(_BULLET + text for text in _preparation_texts(preview, decimal_point)),
            _BULLET
            + QCoreApplication.translate(
                "SolidificationDialog", "Time steps up to the end of the run: {count} of {step} s"
            ).format(count=rows.time_steps, step=rows.time_step_s),
            _BULLET
            + QCoreApplication.translate(
                "SolidificationDialog",
                "The memory is that of the simulation only. The program needs several hundred MB "
                "more, and much more for a model with many triangles: more than 3 GB for 1.3 "
                "million triangles in a measurement.",
            ),
            "",
        ]
    if estimate.warnings or not estimate.missing:  # else the grid was never checked
        lines += _warning_lines(estimate.warnings)
        if not estimate.missing:
            lines.append(
                QCoreApplication.translate(
                    "SolidificationDialog", "More warnings can come with the result."
                )
            )
        lines.append("")
    lines += _input_lines(preview, decimal_point)
    if preview.prepared is not None:
        lines += [
            "",
            QCoreApplication.translate("SolidificationDialog", "Material values:"),
            *(
                _BULLET + _material_text(material, decimal_point)
                for material in preview.prepared.materials
            ),
        ]
    return lines


def _preparation_texts(preview: SolidificationPreview, decimal_point: str) -> list[str]:
    """The time before the simulation, which the duration of the estimate does not count."""
    if preview.preparation_s is None:
        return []
    return [
        QCoreApplication.translate(
            "SolidificationDialog",
            "Before the simulation, the model is prepared again. That comes on top of the "
            "duration: about {duration}, as for this estimate.",
        ).format(duration=time_text(time_cell(preview.preparation_s, decimal_point)))
    ]


def _folder_name(folder: Path) -> str:
    return folder.name or str(folder)  # the root of a disk has no name


def _missing_text(line: str, *, public_chosen: bool) -> str:
    """A missing input, and where the window or the file takes it when its text does not say so."""
    line = _in_file_words(line)
    if line.startswith("alloy_id:") and public_chosen:  # the menu has no alloys there
        remedy = QCoreApplication.translate(
            "SolidificationDialog",
            "The command mrf set-alloy sets it in the project, with the option --public-materials.",
        )
    elif line.startswith("alloy_id:"):
        remedy = QCoreApplication.translate(
            "SolidificationDialog", "Material > Alloy sets it in the project."
        )
    elif line.startswith("up:"):
        remedy = QCoreApplication.translate(
            "SolidificationDialog", "Orientation > Mold top sets it in the project."
        )
    elif line.startswith("outer.open_metal:"):
        remedy = QCoreApplication.translate(
            "SolidificationDialog",
            "It is the table [outer.open_metal] of the input file, with the keys {keys}.",
        ).format(
            keys="kind, heat_transfer_coefficient_w_per_m2_k, environment_temperature_k, source"
        )
    else:
        return line
    return f"{line}. {remedy}"


def _warning_lines(warnings: Sequence[AnalysisWarning]) -> list[str]:
    texts = _unique(warning.message for warning in warnings)
    if not texts:
        return [QCoreApplication.translate("SolidificationDialog", "There are no warnings.")]
    return [
        QCoreApplication.translate(
            "SolidificationDialog", "Warnings, in English ({count}):"
        ).format(count=len(texts)),
        *(_BULLET + text for text in texts),
    ]


def _input_lines(preview: SolidificationPreview, decimal_point: str) -> list[str]:
    """The inputs of the file, so that a wrong unit shows; one that is missing has no line."""
    given = preview.given
    lines = []
    prepared = preview.prepared
    if prepared is not None:
        lines += [
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Casting in voxels"),
                _size(prepared.casting_size_m, decimal_point),
            ),
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Casting volume in voxels"),
                _casting_volume(prepared, decimal_point),
            ),
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Voxel size"),
                _voxel_size(prepared, decimal_point),
            ),
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Pouring temperature"),
                _start_temperature(prepared.pour, decimal_point),
            ),
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Mold temperature"),
                _start_temperature(prepared.mold, decimal_point),
            ),
        ]
    thickness = given.sand_thickness_m
    if thickness is not None:
        if isinstance(thickness, tuple):
            text = ", ".join(
                f"{axis} {_mm(low, decimal_point)} / {_mm(high, decimal_point)}"
                for axis, (low, high) in zip("xyz", thickness, strict=True)
            )
            text = QCoreApplication.translate(
                "SolidificationDialog", "{sizes} mm (minimum / maximum side)"
            ).format(sizes=text)
        else:
            text = QCoreApplication.translate(
                "SolidificationDialog", "{size} mm on every side"
            ).format(size=_mm(thickness, decimal_point))
        if given.mold_above_open_top_m is not None:
            text = f"{text}; {_replaced_thickness(None if prepared is None else prepared.up)}"
        lines.append(
            _labeled(QCoreApplication.translate("SolidificationDialog", "Sand thickness"), text)
        )
    if prepared is not None and prepared.up is not None:
        lines.append(
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Direction that is up"),
                _up_direction(prepared.up),
            )
        )
    if given.mold_above_open_top_m is not None:  # takes the place of the sand thickness there
        lines.append(
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Mold above the open top"),
                f"{_mm(given.mold_above_open_top_m, decimal_point)} mm",
            )
        )
    if given.end_time_s is not None:
        end = f"{_shown(given.end_time_s, decimal_point)} s"
        if given.stop_when_solid:
            end = QCoreApplication.translate(
                "SolidificationDialog", "{time}, or when all metal is solid"
            ).format(time=end)
        lines.append(
            _labeled(QCoreApplication.translate("SolidificationDialog", "End of the run"), end)
        )
    if not given.metal_contents:
        lines.append(
            QCoreApplication.translate("SolidificationDialog", "Every metal voxel counts as full.")
        )
    if given.open_casting_top:
        lines.append(
            QCoreApplication.translate("SolidificationDialog", "The top of the casting is open.")
        )
    if given.outer is not None:
        if given.outer.open_metal is not None:
            lines.append(
                _labeled(
                    QCoreApplication.translate("SolidificationDialog", "Open metal surface"),
                    _condition(given.outer.open_metal, decimal_point),
                )
            )
        lines += [
            _labeled(_side(side), _condition(condition, decimal_point))
            for side, condition in given.outer.sides.items()
        ]
    for body, size_m in zip(given.bodies, preview.body_sizes_m, strict=True):
        parts = [_use(body.role.value), _size(size_m, decimal_point), body.path.name]
        if body.material is not None:
            parts.insert(1, body.material)
        if body.unit is not None:
            parts.append(
                QCoreApplication.translate("SolidificationDialog", "unit {unit}").format(
                    unit=body.unit
                )
            )
        if body.open_top:
            parts.append(QCoreApplication.translate("SolidificationDialog", "open top"))
        lines.append(
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Body {name}").format(
                    name=body.name
                ),
                ", ".join(parts),
            )
        )
    for point in given.thermocouples:
        x, y, z = (_mm(value, decimal_point) for value in point.position_m)
        lines.append(
            _labeled(
                QCoreApplication.translate("SolidificationDialog", "Thermocouple {name}").format(
                    name=point.name
                ),
                f"x {x}, y {y}, z {z} mm",
            )
        )
    heading = QCoreApplication.translate("SolidificationDialog", "Inputs:")
    return [heading, *(_BULLET + line for line in lines)]


def _labeled(label: str, text: str) -> str:
    return f"{label}: {text}"


def _shown(value: float, decimal_point: str) -> str:
    return localize_number(format_significant(value, _INPUT_DIGITS), decimal_point)


def _mm(length_m: float, decimal_point: str) -> str:
    return _shown(m_to_mm(length_m), decimal_point)


def _temperature(value_k: float, decimal_point: str) -> str:
    kelvin, celsius = (_shown(value, decimal_point) for value in (value_k, k_to_degc(value_k)))
    return f"{kelvin} K ({celsius} °C)"


def _start_temperature(value: StartTemperature, decimal_point: str) -> str:
    text = f"{_temperature(value.value_k, decimal_point)}, {_sources(value.source_keys)}"
    if value.from_profile:
        text = QCoreApplication.translate(
            "SolidificationDialog", "{value}, from the foundry profile"
        ).format(value=text)
    return text


def _sources(keys: Sequence[str]) -> str:
    if not keys:
        return QCoreApplication.translate("SolidificationDialog", "no source")
    return QCoreApplication.translate("SolidificationDialog", "sources: {keys}").format(
        keys=", ".join(keys)
    )


def _size(size_m: Sequence[float], decimal_point: str) -> str:
    """Three lengths that were calculated, with the digits of the command."""
    texts = (localize_number(format_significant(m_to_mm(x)), decimal_point) for x in size_m)
    return f"{' x '.join(texts)} mm"


def _casting_volume(prepared: PreparedValues, decimal_point: str) -> str:
    """What the command has on its line about the volume of the casting on the grid."""
    text = _grid_volume(prepared, decimal_point)
    on_grid, counted = (
        format_significant(m3_to_cm3(volume_m3), _RESULT_DIGITS)
        for volume_m3 in (prepared.casting_volume_m3, prepared.counted_volume_m3)
    )
    if counted == on_grid:
        return text
    return QCoreApplication.translate(
        "SolidificationDialog", "{text}; the run counts {volume} cm³ of metal"
    ).format(text=text, volume=localize_number(counted, decimal_point))


def _grid_volume(prepared: PreparedValues, decimal_point: str) -> str:
    """The volume of the voxels of the casting beside that of its model."""
    volume_m3, model_m3 = prepared.casting_volume_m3, prepared.model_volume_m3
    volume = localize_number(
        format_significant(m3_to_cm3(volume_m3), _RESULT_DIGITS), decimal_point
    )
    if model_m3 is None or model_m3 <= 0.0:
        return QCoreApplication.translate(
            "SolidificationDialog",
            "{volume} cm³; the volume of the model is not known (see the warnings)",
        ).format(volume=volume)
    difference = deviation_percent((volume_m3 - model_m3) / model_m3, limit=None)
    return QCoreApplication.translate(
        "SolidificationDialog",
        "{volume} cm³, {difference} % from the model volume of {model} cm³",
    ).format(
        volume=volume,
        difference=localize_number(difference, decimal_point),
        model=format_quantity(m3_to_cm3(model_m3), decimal_point),
    )


def _voxel_size(prepared: PreparedValues, decimal_point: str) -> str:
    """The voxel size, and what set it when the input file does not give it."""
    size = _size(prepared.spacing_m, decimal_point)
    texts = {
        "thinnest_wall": QCoreApplication.translate(
            "SolidificationDialog", "{size} (from the thinnest wall)"
        ),
        "cell_budget": QCoreApplication.translate(
            "SolidificationDialog", "{size} (from the cell budget)"
        ),
        "cell_limit": QCoreApplication.translate(
            "SolidificationDialog", "{size} (from the cell limit)"
        ),
    }
    return texts.get(prepared.spacing_source, "{size}").format(size=size)


def _condition(condition: OuterCondition, decimal_point: str) -> str:
    if isinstance(condition, Convection):
        source = _sources(() if is_placeholder_key(condition.source) else (condition.source,))
        return QCoreApplication.translate(
            "SolidificationDialog", "{coefficient} W/(m²·K), environment {temperature}, {source}"
        ).format(
            coefficient=_shown(condition.heat_transfer_coefficient_w_per_m2_k, decimal_point),
            temperature=_temperature(condition.environment_temperature_k, decimal_point),
            source=source,
        )
    if isinstance(condition, SymmetryPlane):
        return QCoreApplication.translate("SolidificationDialog", "plane of symmetry")
    return QCoreApplication.translate("SolidificationDialog", "no heat passes")


def _up_direction(up: UpDirection) -> str:
    # Written as the mold top in the main window, so that the two can be compared.
    direction = ("+" if up.upwards else "\N{MINUS SIGN}") + "XYZ"[up.axis]
    text = (
        QCoreApplication.translate("SolidificationDialog", "{direction}, from the input file")
        if up.from_input_file
        else QCoreApplication.translate(
            "SolidificationDialog", "{direction}, the mold top of the project"
        )
    )
    return text.format(direction=direction)


def _replaced_thickness(up: UpDirection | None) -> str:
    """Where the sand thickness is not used; ``up`` is not known while inputs are missing."""
    if up is None:
        return QCoreApplication.translate(
            "SolidificationDialog",
            "not used on the upper side, where the mold height above the open top replaces it",
        )
    return QCoreApplication.translate(
        "SolidificationDialog",
        "not used on {side}, where the mold height above the open top replaces it",
    ).format(side=f"{'xyz'[up.axis]}_{'max' if up.upwards else 'min'}")


def _side(side: Side) -> str:
    # The key of the input file, which is the same in every language.
    return QCoreApplication.translate("SolidificationDialog", "Side {name}").format(name=side.value)


def _use(use: str) -> str:
    """What a material or a body is used for."""
    texts = {
        ALLOY: QCoreApplication.translate("SolidificationDialog", "alloy"),
        SAND: QCoreApplication.translate("SolidificationDialog", "sand"),
        BodyRole.RISER.value: QCoreApplication.translate("SolidificationDialog", "riser"),
        BodyRole.GATING.value: QCoreApplication.translate("SolidificationDialog", "gating system"),
        BodyRole.CHILL.value: QCoreApplication.translate("SolidificationDialog", "chill"),
        BodyRole.SLEEVE.value: QCoreApplication.translate("SolidificationDialog", "sleeve"),
        BodyRole.CORE.value: QCoreApplication.translate("SolidificationDialog", "core"),
    }
    return texts.get(use, use)


def _material_text(material: MaterialValues, decimal_point: str) -> str:
    values = "; ".join(_property_text(value, decimal_point) for value in material.values)
    if not material.uses:
        return QCoreApplication.translate(
            "SolidificationDialog", "Contact of the alloy with {name}: {values}"
        ).format(name=material.name, values=values)
    uses = ", ".join(_use(use) for use in material.uses)
    return f"{material.name} ({uses}): {values}"


def _property_text(value: PropertyValues, decimal_point: str) -> str:
    unit = _UNIT_TEXTS.get(value.unit, value.unit)
    if value.from_k is None or value.to_k is None:
        text = (
            _temperature(value.first, decimal_point)
            if value.unit == "K"
            else f"{_shown(value.first, decimal_point)} {unit}"
        )
    else:
        text = _shown(value.first, decimal_point)
        if value.last != value.first:
            text = QCoreApplication.translate("SolidificationDialog", "{low} to {high}").format(
                low=text, high=_shown(value.last, decimal_point)
            )
        if value.basis is None:
            text = f"{text} {unit}"
        elif value.basis == "volume":
            text = QCoreApplication.translate("SolidificationDialog", "{range} by volume").format(
                range=text
            )
        else:
            text = QCoreApplication.translate("SolidificationDialog", "{range} by mass").format(
                range=text
            )
        text = QCoreApplication.translate(
            "SolidificationDialog", "{values} from {low} to {high}"
        ).format(
            values=text,
            low=_temperature(value.from_k, decimal_point),
            high=_temperature(value.to_k, decimal_point),
        )
    text = f"{_property_label(value.prop)} {text}"
    if value.only_checked:
        text = QCoreApplication.translate("SolidificationDialog", "{value} (only checked)").format(
            value=text
        )
    return text


def _property_label(prop: str) -> str:
    texts = {
        "density_solid_kg_per_m3": QCoreApplication.translate(
            "SolidificationDialog", "solid density"
        ),
        "density_liquid_kg_per_m3": QCoreApplication.translate(
            "SolidificationDialog", "liquid density"
        ),
        "liquidus_temperature_k": QCoreApplication.translate("SolidificationDialog", "liquidus"),
        "solidus_temperature_k": QCoreApplication.translate("SolidificationDialog", "solidus"),
        "melting_temperature_k": QCoreApplication.translate(
            "SolidificationDialog", "melting temperature"
        ),
        "solid_fraction": QCoreApplication.translate("SolidificationDialog", "solid fraction"),
        "latent_heat_j_per_kg": QCoreApplication.translate("SolidificationDialog", "latent heat"),
        "enthalpy_j_per_kg": QCoreApplication.translate("SolidificationDialog", "enthalpy"),
        "specific_heat_j_per_kg_k": QCoreApplication.translate(
            "SolidificationDialog", "specific heat"
        ),
        "thermal_conductivity_w_per_m_k": QCoreApplication.translate(
            "SolidificationDialog", "thermal conductivity"
        ),
        "heat_transfer_coefficient_w_per_m2_k": QCoreApplication.translate(
            "SolidificationDialog", "heat transfer coefficient"
        ),
    }
    return texts.get(prop, prop)


# --- after the run --------------------------------------------------------------------------


def outcome_lines(outcome: SolidificationOutcome) -> list[str]:
    """The summary of a run and all its warnings, also those shown before it."""
    return [
        QCoreApplication.translate("SolidificationDialog", "Result:"),
        *(_BULLET + text for text in summary_texts(outcome.rows)),
        "",
        *_warning_lines(outcome.warnings),
    ]


def error_message(
    error: BaseException,
    decimal_point: str,
    *,
    unsure_file: Path | None = None,
    public_materials: Path | None = None,
    profile: Path | None = None,
    holds_analyses: bool = False,
) -> str:
    """Why an estimate or a run gave no result, in the current language.

    ``unsure_file`` is the results file of a run that may have been written although the run
    failed: the save was allowed, and what became of it is not known. ``public_materials`` is the
    folder that was chosen for them and ``profile`` that of the foundry profile: a profile loads on
    top of the public materials, so only the error tells which of the two is wrong, or that they do
    not fit together. ``holds_analyses`` tells that the main window lists analyses of the project:
    when the file holds another casting model, only that window has them.
    """
    if isinstance(error, ProjectReplacedError):
        return _project_replaced_text(holds_analyses=holds_analyses)
    if public_materials is not None and isinstance(error, (MaterialLoadError, ProfileLoadError)):
        profile = None if profile is None else profile.absolute()
        if _is_about_public_materials(error, public_materials.absolute(), profile):
            return QCoreApplication.translate(
                "SolidificationDialog",
                "The folder {folder} cannot be used as the public materials. Choose another one. "
                "The reason is below.",
            ).format(folder=_folder_name(public_materials))
        if (
            profile is not None
            and error.path.is_relative_to(profile / MATERIALS_DIR)
            and any(text in error.message for text in _BETWEEN_LAYERS)
        ):
            return QCoreApplication.translate(
                "SolidificationDialog",
                "The folder {folder}, chosen for the public materials, and the foundry profile do "
                "not fit together. Check both. The reason is below.",
            ).format(folder=_folder_name(public_materials))
    if isinstance(error, ResultsNotSavedError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The simulation has ended, but its results file was not written. The summary is below. "
            "{reason}",
        ).format(reason=error_message(error.error, decimal_point))
    text = _reason(error, decimal_point)
    if unsure_file is not None:
        text = "\n".join(
            (
                text,
                QCoreApplication.translate(
                    "SolidificationDialog",
                    "This came while the results file was being written. {file} can be missing, or "
                    "it can still be the earlier file that was to be replaced: check its time "
                    "before you use it.",
                ).format(file=unsure_file.name),
            )
        )
    return text


def _project_replaced_text(*, holds_analyses: bool) -> str:
    if holds_analyses:
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The project file now holds another casting model than the one in the main window, so "
            "nothing was calculated. To keep the analyses listed in the main window, first save "
            "the project under another name there (File > Save as), then estimate again. Opening "
            "the project again without that drops them.",
        )
    return QCoreApplication.translate(
        "SolidificationDialog",
        "The project file now holds another casting model than the one in the main window, so "
        "nothing was calculated. Open the project again in the main window, then estimate again.",
    )


def _is_about_public_materials(
    error: MaterialLoadError | ProfileLoadError, public: Path, profile: Path | None
) -> bool:
    """Whether ``error`` is about a path in ``public`` and not about one of the profile."""
    path = error.path
    if not path.is_relative_to(public):
        return False
    if path.parent == public and error.message == UNLOADED_PATH_MESSAGE:
        return True  # a folder in it that should not be there, which can be the profile
    # A profile inside the folder has its own errors.
    return (
        profile is None
        or profile == public
        or not (profile.is_relative_to(public) and path.is_relative_to(profile))
    )


def is_about_old_place(error: BaseException, old: Path, new: Path) -> bool:
    """Whether a run was refused for a place that no longer counts with ``new`` as results file.

    ``old`` is the results file of that run. An error about its folder still counts when ``new`` is
    in the same one. ``False`` for an error about the inputs, and for
    :class:`ResultsNotSavedError`: that run has a result.
    """
    if new == old:
        return False
    if type(error) is ValueError:
        return str(error).startswith(_RESULTS_PLACE)
    if not isinstance(error, OSError) or error.filename is None:
        return False
    if isinstance(error, TemporaryFolderError):  # also when the results file is in that folder
        return False
    name = str(error.filename)
    if isinstance(error, (ResultsFolderMissingError, ResultsFolderNotWritableError)):
        return name not in _folders(new)
    # The other errors about the place name the file, or its folder where a link is resolved.
    return name == str(old) or (name in _folders(old) and name not in _folders(new))


def _folders(results: Path) -> set[str]:
    """The folder of ``results``, as it was chosen and with links resolved."""
    folders = {str(results.parent)}
    with contextlib.suppress(OSError):  # some network errors
        folders.add(str(Path(os.path.realpath(results)).parent))
    return folders


def _is_out_of_space(error: BaseException) -> bool:
    """Whether the disk is full, or the part of it that the user may fill (a quota)."""
    return isinstance(error, OSError) and error.errno in _OUT_OF_SPACE_ERRNOS


def _reason(error: BaseException, decimal_point: str) -> str:
    if isinstance(error, InputsChangedError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "{file} was changed after the estimate. Estimate again before you start.",
        ).format(file=error.path.name)
    if isinstance(error, ProjectMissingError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The project {file} was not found. It may have been moved, renamed or deleted. Put "
            "the file back, or open the project from its new place, then estimate again.",
        ).format(file=Path(error.filename).name)
    if isinstance(error, ResultsFolderMissingError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The folder {folder}, chosen for the results file, was not found. Create the folder "
            "or choose another results file, then start the simulation.",
        ).format(folder=_folder_name(Path(error.filename)))
    if isinstance(error, ResultsFolderNotWritableError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The results file cannot be written to the folder {folder}: there is no write "
            "permission, or the disk is read-only. Choose another results file, then start the "
            "simulation.",
        ).format(folder=_folder_name(Path(error.filename)))
    if isinstance(error, SolidificationInputFileError):
        return QCoreApplication.translate(
            "SolidificationDialog", "The input file cannot be used. The reason is below."
        )
    if isinstance(error, (ProfileLoadError, ProfileResolutionError, MaterialLoadError)):
        return QCoreApplication.translate(
            "SolidificationDialog", "The foundry profile cannot be used. The reason is below."
        )
    if isinstance(error, ResultsFileTooLargeError):
        size, limit = (
            localize_number(text, decimal_point)
            for text in format_megabytes(error.size_bytes, error.limit_bytes)
        )
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The results file would need up to {size} MB, more than the largest one, {limit} MB. "
            "Give fewer output_times_s or thermocouples, a shorter end_time_s or a larger "
            "spacing_m in the input file.",
        ).format(size=size, limit=limit)
    if isinstance(error, TemporaryFolderError) and _is_out_of_space(error):
        # The whole path: nobody chose this folder in the window, and its disk is what matters.
        return QCoreApplication.translate(
            "SolidificationDialog",
            "There is not enough free disk space in the folder for temporary files, {folder}. "
            "Free some space on its disk, then try again.",
        ).format(folder=error.filename)
    if _is_out_of_space(error):
        return QCoreApplication.translate(
            "SolidificationDialog", "There is not enough free disk space for the results file."
        )
    if isinstance(error, ImportError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "This installation cannot write results files, because a component is missing.",
        )
    if isinstance(error, CellLimitError):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The grid would have too many voxels. Check the unit of every body and of the "
            "casting, and spacing_m and sand_thickness_m, both in meters, in the input file.",
        )
    if type(error) is ValueError and str(error).startswith(_RESULTS_PLACE):
        if _MODEL_OF_BODY in str(error):
            return QCoreApplication.translate(
                "SolidificationDialog",
                "The results file must not replace the model of a body. Choose another results "
                "file.",
            )
        return QCoreApplication.translate(
            "SolidificationDialog",
            "The results file cannot be written there. Choose another one. The reason is below.",
        )
    if isinstance(error, _KNOWN_VALUE_ERRORS) or not isinstance(error, ValueError):
        return describe_error(error)
    text = QCoreApplication.translate(
        "SolidificationDialog", "The simulation cannot use these inputs. The reason is below."
    )
    if _KELVIN.search(str(error)):  # degrees Celsius in the file are the usual reason
        text = " ".join(
            (
                text,
                QCoreApplication.translate(
                    "SolidificationDialog",
                    "Temperatures in the input file are in K, not in °C.",
                ),
            )
        )
    return text


def error_detail(error: BaseException) -> list[str]:
    """The English reason of ``error`` under its heading."""
    if isinstance(error, ResultsNotSavedError):
        error = error.error
    if isinstance(error, CellLimitError):
        detail = str(error).split(";", 1)[0]  # the rest is about an argument of a function
    elif type(error) is ValueError:
        detail = _in_file_words(str(error))
    else:
        detail = _in_file_words(technical_detail(error))
    return [
        QCoreApplication.translate("SolidificationDialog", "Details, in English:"),
        _BULLET + detail,
    ]


# --- the sheet of a run ---------------------------------------------------------------------


def sheet_failure_lines(failure: SheetFailure) -> list[str]:
    """The English reason why a run has no sheet, under its heading."""
    return [
        QCoreApplication.translate("SolidificationDialog", "Why there is no sheet, in English:"),
        _BULLET + failure.reason,
    ]


def sheet_error_reason(error: Exception) -> str:
    """Why ``write_solidification_sheet`` did not write the sheet, in the current language."""
    if isinstance(error, (PdfFontsMissingError, PdfQtMissingError)):
        return QCoreApplication.translate(
            "SolidificationDialog",
            "This installation cannot write a PDF, because a component or the fonts are missing. "
            "Save the sheet as HTML.",
        )
    if isinstance(error, FileNotFoundError):  # the sheet itself need not exist
        return QCoreApplication.translate(
            "SolidificationDialog", "The folder was not found. Choose another one."
        )
    if _is_out_of_space(error):
        return QCoreApplication.translate(
            "SolidificationDialog", "There is not enough free disk space for the sheet."
        )
    if type(error) is not ValueError:
        return describe_error(error)
    # The class of the error does not tell these places apart, only its text does.
    texts = {
        "suffix of a project": QCoreApplication.translate(
            "SolidificationDialog",
            "The name ends in .mrcast, the suffix of a project, or is a link to such a file.",
        ),
        "from the input file": QCoreApplication.translate(
            "SolidificationDialog", "The sheet must not replace the input file."
        ),
        "from the results file": QCoreApplication.translate(
            "SolidificationDialog", "The sheet must not replace the results file."
        ),
        "folder with materials": QCoreApplication.translate(
            "SolidificationDialog",
            "The folder belongs to the foundry profile or to the public materials. Choose another "
            "one.",
        ),
        "from the model of a body": QCoreApplication.translate(
            "SolidificationDialog", "The sheet must not replace the model of a body."
        ),
    }
    for part, text in texts.items():
        if part in str(error):
            return text
    return describe_error(error)
