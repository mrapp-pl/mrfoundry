"""Texts of a solidification run for a window, in the language of the user interface.

They stand around the numbers of :mod:`mrfoundry.app.solidification_rows`: the stages, the
estimate, the progress and the summary. :mod:`mrfoundry.app.solidification_dialog` and
:mod:`mrfoundry.app.solidification_results_window` show them; the functions need only
:class:`~PySide6.QtCore.QCoreApplication`, no widget. ``mrf solidify`` prints its own English lines.
The rows must be made with the decimal separator of the language
(:func:`mrfoundry.app.languages.language_decimal_point`).

The warnings of a run are not translated here: their English message is on every warning, and
:meth:`mrfoundry.app.field_panel.FieldPanel.warning_message` knows only those of the analysis.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from mrfoundry.app.feeding_zone_rows import POSITION_SEPARATOR
from mrfoundry.app.solidification_job import STAGE_BODY_IMPORT
from mrfoundry.app.solidification_rows import (
    EarlyRiser,
    EstimateRows,
    ProgressRow,
    SolidificationRows,
    TimeCell,
)
from mrfoundry.mesh import MaterialCategory
from mrfoundry.workflow import (
    STAGE_GRID_GENERATION,
    STAGE_MATERIAL_DOMAIN,
    STAGE_MODEL_IMPORT,
    STAGE_RUN_ESTIMATE,
    STAGE_SOLIDIFICATION,
)

__all__ = [
    "estimate_texts",
    "kind_text",
    "progress_text",
    "stage_text",
    "summary_texts",
    "time_text",
]


def stage_text(stage: str) -> str:
    """What the run is doing, by the key of its stage; the key itself for an unknown one."""
    texts = {
        STAGE_BODY_IMPORT: QCoreApplication.translate(
            "SolidificationTexts", "Reading the models of the other bodies..."
        ),
        STAGE_MODEL_IMPORT: QCoreApplication.translate(
            "SolidificationTexts", "Reading the casting model..."
        ),
        STAGE_GRID_GENERATION: QCoreApplication.translate(
            "SolidificationTexts", "Generating the voxel grid..."
        ),
        STAGE_MATERIAL_DOMAIN: QCoreApplication.translate(
            "SolidificationTexts", "Placing the bodies and the sand on the grid..."
        ),
        STAGE_RUN_ESTIMATE: QCoreApplication.translate(
            "SolidificationTexts", "Estimating the run..."
        ),
        STAGE_SOLIDIFICATION: QCoreApplication.translate(
            "SolidificationTexts", "Simulating the solidification..."
        ),
    }
    return texts.get(stage, stage)


def kind_text(category: MaterialCategory) -> str:
    """The name of a kind of metal."""
    texts = {
        MaterialCategory.CASTING: QCoreApplication.translate("SolidificationTexts", "Casting"),
        MaterialCategory.RISER: QCoreApplication.translate("SolidificationTexts", "Riser"),
        MaterialCategory.GATING: QCoreApplication.translate("SolidificationTexts", "Gating system"),
    }
    return texts[category]


def time_text(cell: TimeCell) -> str:
    """A time with its units."""
    if cell.days is not None:
        return QCoreApplication.translate(
            "SolidificationTexts", "{seconds} s ({days} days)"
        ).format(seconds=cell.seconds, days=cell.days)
    if cell.hours is not None:
        return QCoreApplication.translate("SolidificationTexts", "{seconds} s ({hours} h)").format(
            seconds=cell.seconds, hours=cell.hours
        )
    if cell.minutes is None:
        return QCoreApplication.translate("SolidificationTexts", "{seconds} s").format(
            seconds=cell.seconds
        )
    return QCoreApplication.translate("SolidificationTexts", "{seconds} s ({minutes} min)").format(
        seconds=cell.seconds, minutes=cell.minutes
    )


def estimate_texts(rows: EstimateRows, *, may_end_earlier: bool) -> list[str]:
    """The lines of an estimate; ``may_end_earlier`` when the run stops once all metal is solid."""
    lines = [
        QCoreApplication.translate(
            "SolidificationTexts", "Voxels: {cells}, {metal_cells} of them metal"
        ).format(cells=rows.cells, metal_cells=rows.metal_cells),
        QCoreApplication.translate("SolidificationTexts", "Memory: about {memory} MB").format(
            memory=rows.memory_mb
        ),
    ]
    if rows.duration is None:
        return lines
    if may_end_earlier:
        text = QCoreApplication.translate(
            "SolidificationTexts", "Duration on this computer: at most about {duration}"
        )
    else:
        text = QCoreApplication.translate(
            "SolidificationTexts", "Duration on this computer: about {duration}"
        )
    return [*lines, text.format(duration=time_text(rows.duration))]


def progress_text(row: ProgressRow) -> str:
    """One line for the progress of the run."""
    return QCoreApplication.translate(
        "SolidificationTexts",
        "Simulated: {time}. Solid metal: {percent} %. Time left: at most about {remaining}.",
    ).format(
        time=time_text(row.time), percent=row.solid_percent, remaining=time_text(row.remaining)
    )


def _early_riser_text(riser: EarlyRiser) -> str:
    """The note on a riser that was solid before the casting, with the meaning of the command."""
    if riser.casting_solid_after_s is None:
        text = QCoreApplication.translate(
            "SolidificationTexts",
            "Riser ({name}) was solid after {time} s, before the casting (part of it not solid at "
            "the end of the run, {end} s): from then on it feeds nothing.",
        ).format(name=riser.name, time=riser.solid_after_s, end=riser.end_s)
    else:
        text = QCoreApplication.translate(
            "SolidificationTexts",
            "Riser ({name}) was solid after {time} s, before the casting ({casting_time} s): from "
            "then on it feeds nothing.",
        ).format(
            name=riser.name, time=riser.solid_after_s, casting_time=riser.casting_solid_after_s
        )
    if not riser.separate_castings:
        return text
    more = QCoreApplication.translate(
        "SolidificationTexts",
        "The casting model holds separate bodies, and the riser is compared with all of them "
        "together: the casting that this riser feeds may have been solid first.",
    )
    return f"{text} {more}"


def summary_texts(rows: SolidificationRows) -> list[str]:
    """The lines of a result, without its warnings (only counted)."""
    lines = []
    if rows.stopped:
        lines.append(
            QCoreApplication.translate(
                "SolidificationTexts", "Stopped by the user at {time}."
            ).format(time=time_text(rows.end))
        )
    if rows.solid_after is not None:
        lines.append(
            QCoreApplication.translate(
                "SolidificationTexts", "All metal is solid after {time}."
            ).format(time=time_text(rows.solid_after))
        )
    else:
        lines.append(
            QCoreApplication.translate(
                "SolidificationTexts",
                "Not all metal is solid: {percent} % of it was not solid at {time}.",
            ).format(percent=rows.unfinished_percent, time=time_text(rows.end))
        )
    for body in rows.bodies:
        kind = kind_text(body.category)
        if body.category is not MaterialCategory.CASTING:
            kind = f"{kind} ({body.name})"
        if body.unfinished_percent is None:
            text = QCoreApplication.translate(
                "SolidificationTexts", "{kind}: no voxel, so no time"
            ).format(kind=kind)
        elif body.solid_after is not None:
            text = QCoreApplication.translate(
                "SolidificationTexts", "{kind}: solid after {time}, volume {volume} cm³"
            ).format(
                kind=kind,
                time=time_text(body.solid_after),
                volume=body.volume_cm3,
            )
        else:
            text = QCoreApplication.translate(
                "SolidificationTexts",
                "{kind}: {percent} % not solid at the end, volume {volume} cm³",
            ).format(
                kind=kind,
                percent=body.unfinished_percent,
                volume=body.volume_cm3,
            )
        lines.append(text)
    lines += [_early_riser_text(riser) for riser in rows.early_risers]
    if rows.last_place is not None:
        lines.append(
            QCoreApplication.translate(
                "SolidificationTexts", "Last place to freeze (x; y; z): {position} mm ({kind})"
            ).format(
                position=POSITION_SEPARATOR.join(rows.last_place.position_mm),
                kind=kind_text(rows.last_place.category),
            )
        )
    lines.append(
        QCoreApplication.translate("SolidificationTexts", "Warnings: {count}").format(
            count=rows.warning_count
        )
    )
    return lines
