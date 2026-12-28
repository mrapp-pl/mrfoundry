"""What a window shows before a solidification run: the estimate, the inputs and the materials.

:func:`solidification_preview_job` does the work of
:func:`~mrfoundry.app.solidification_job.solidification_estimate_job` in a child process and adds
the content of the input file and the values of the materials, so that a wrong unit or a wrong
material shows before the start. The values are the ones that ``mrf solidify`` prints there. They
come from the files of the estimate: when one of them was changed meanwhile, the job raises
:class:`~mrfoundry.app.solidification_job.InputsChangedError`.

**Contacts.** The heat transfer coefficients shown are those of the alloy with every material that
the input file names. Which of the bodies touch the metal is known only on the grid, which the
estimate does not return, so a coefficient can be shown that the run does not need.

This module loads neither Qt nor PyVista, has no formula and no default for a physical value.
Everything is in SI; :mod:`mrfoundry.app.solidification_dialog_texts` makes the texts.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from mrfoundry.app.child_jobs import ChildJob, _temporary_folder
from mrfoundry.app.cli_solidify import _ONLY_CHECKED, _PROPERTIES
from mrfoundry.app.report_export import read_project_once
from mrfoundry.app.solidification_input_file import (
    SolidificationInputFile,
    read_solidification_input_file,
)
from mrfoundry.app.solidification_job import (
    InputsChangedError,
    SolidificationEstimate,
    SolidificationRequest,
    _estimate_job,
    _file_hash,
    _resolver,
)
from mrfoundry.app.solver_process import JobReport
from mrfoundry.core.materials import ResolvedMaterial, ScalarProperty, TableProperty

__all__ = [
    "ALLOY",
    "SAND",
    "MaterialValues",
    "PropertyValues",
    "SolidificationPreview",
    "solidification_preview_job",
]

ALLOY, SAND = "alloy", "sand"
"""Uses of a material besides the values of :class:`~mrfoundry.workflow.BodyRole`."""


@dataclass(frozen=True)
class PropertyValues:
    """One property of a material, or the range of its table.

    Attributes:
        prop: its key, such as ``latent_heat_j_per_kg``.
        first: the value; of a table the lowest, and of ``solid_fraction`` the highest.
        last: the other end of the range; equal to ``first`` for a single value.
        unit: the unit of both.
        from_k: lowest temperature of the table, and of ``solid_fraction`` the one up to which the
            metal is solid; ``None`` for a single value.
        to_k: the other end of that range.
        basis: ``"mass"`` or ``"volume"`` for ``solid_fraction``, else ``None``.
        only_checked: the run only checks this value and does not calculate with it.
    """

    prop: str
    first: float
    last: float
    unit: str
    from_k: float | None = None
    to_k: float | None = None
    basis: str | None = None
    only_checked: bool = False


@dataclass(frozen=True)
class MaterialValues:
    """The values of one material, or of the contact of the alloy with it.

    Attributes:
        name: the id of the material; for a contact that of the material that the alloy touches.
        uses: what it is used for: :data:`ALLOY`, :data:`SAND` or roles of bodies; empty for a
            contact.
        values: its properties that a run uses.
    """

    name: str
    uses: tuple[str, ...]
    values: tuple[PropertyValues, ...]


@dataclass(frozen=True)
class SolidificationPreview:
    """What is known before a run.

    Attributes:
        estimate: the estimate, with its warnings and the missing inputs.
        given: the content of the input file.
        alloy_id: the alloy of the input file or of the project; ``None`` when neither has one.
        materials: the values of the materials; empty when inputs are missing.
    """

    estimate: SolidificationEstimate
    given: SolidificationInputFile
    alloy_id: str | None
    materials: tuple[MaterialValues, ...]


def solidification_preview_job(request: SolidificationRequest) -> ChildJob[SolidificationPreview]:
    """The estimate of ``request`` with its inputs and materials, as a job in a child process."""
    return ChildJob(_preview_job, (request, _temporary_folder()), _unchanged)


def _unchanged(received: SolidificationPreview) -> SolidificationPreview:
    return received


# --- in the child ---------------------------------------------------------------------------


def _preview_job(
    report: JobReport, request: SolidificationRequest, temporary_folder: str | None
) -> SolidificationPreview:
    estimate = _estimate_job(report, request, temporary_folder)
    hashes = dict(estimate.hashes)

    given = read_solidification_input_file(request.inputs)
    if _file_hash(request.inputs) != hashes[request.inputs]:
        raise InputsChangedError(request.inputs)
    alloy_id = given.alloy_id
    if alloy_id is None:
        project, project_hash = read_project_once(request.project)
        if project_hash != hashes[request.project]:
            raise InputsChangedError(request.project)
        alloy_id = project.project.alloy_id

    materials: tuple[MaterialValues, ...] = ()
    if estimate.estimate is not None:
        resolver = _resolver(request)
        assert resolver is not None  # without one, the materials are missing
        assert resolver.materials is not None  # the same
        profile = resolver.profile
        if profile is not None and profile.content_hash != hashes[profile.directory]:
            raise InputsChangedError(profile.directory)
        assert alloy_id is not None  # the estimate has named it otherwise
        materials = _materials(alloy_id, given, resolver.materials)
    return SolidificationPreview(estimate, given, alloy_id, materials)


def _materials(
    alloy_id: str, given: SolidificationInputFile, materials: Mapping[str, ResolvedMaterial]
) -> tuple[MaterialValues, ...]:
    """The alloy, the sand and the materials of the bodies, then the contacts of the alloy."""
    uses: dict[str, list[str]] = {alloy_id: [ALLOY]}
    for name, use in (
        (given.sand_material, SAND),
        *((body.material, body.role.value) for body in given.bodies),
    ):
        if name is not None and use not in uses.setdefault(name, []):
            uses[name].append(use)
    return (
        *(MaterialValues(name, tuple(use), _values(materials[name])) for name, use in uses.items()),
        *(
            MaterialValues(name, (), _values(contact))
            for name in uses
            for contact in materials.values()
            if (contact.material.alloy_id, contact.material.mold_id) == (alloy_id, name)
        ),
    )


def _values(material: ResolvedMaterial) -> tuple[PropertyValues, ...]:
    """The properties of ``material`` that a run uses, as ``mrf solidify`` chooses them."""
    entries = {resolved.entry.prop: resolved.entry for resolved in material.entries.values()}
    fraction = entries.get("solid_fraction")
    if fraction is None or fraction.basis != "volume":
        entries.pop("density_liquid_kg_per_m3", None)  # only converts a fraction by volume
    return tuple(
        _value(entries[prop], only_checked=fraction is not None and prop in _ONLY_CHECKED)
        for prop in _PROPERTIES
        if prop in entries
    )


def _value(entry: ScalarProperty | TableProperty, *, only_checked: bool) -> PropertyValues:
    if isinstance(entry, ScalarProperty):
        return PropertyValues(
            entry.prop, entry.value, entry.value, entry.unit, only_checked=only_checked
        )
    points = list(zip(entry.temperature_k, entry.values, strict=True))
    low, high = min(entry.values), max(entry.values)
    if entry.prop == "solid_fraction":
        # The range of the whole table would hide where the metal freezes.
        return PropertyValues(
            entry.prop,
            high,
            low,
            entry.unit,
            from_k=max(at for at, value in points if value == high),
            to_k=min(at for at, value in points if value == low),
            basis=entry.basis,
        )
    return PropertyValues(
        entry.prop,
        low,
        high,
        entry.unit,
        from_k=points[0][0],
        to_k=points[-1][0],
        only_checked=only_checked,
    )
