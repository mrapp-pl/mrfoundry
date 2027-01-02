"""What a window shows before a solidification run: the estimate, the inputs and the materials.

:func:`solidification_preview_job` gives the estimate of
:func:`~mrfoundry.app.solidification_job.solidification_estimate_job` and, from the same files and
the same grid, what ``mrf solidify`` prints before a run: the inputs with the size of every body,
the size and the volume of the casting, the size of the voxels and what set it, and the values of
the materials. A wrong unit or a wrong material shows there. The estimate alone does not have them.

It uses the steps of :mod:`mrfoundry.app.solidification_job`, so that nothing is read or prepared a
second time. This module loads neither Qt nor PyVista, has no formula and no default for a physical
value. Everything is in SI; :mod:`mrfoundry.app.solidification_dialog_texts` makes the texts.
"""

from __future__ import annotations

import hashlib
import tempfile
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from mrfoundry.app.child_jobs import ChildJob, _name_temporary_paths, _temporary_folder
from mrfoundry.app.cli_solidify import _ONLY_CHECKED, _PROPERTIES
from mrfoundry.app.solidification_input_file import SolidificationInputFile, missing_inputs
from mrfoundry.app.solidification_job import (
    SolidificationEstimate,
    SolidificationRequest,
    _prepare,
    _read,
    _require_results_place,
)
from mrfoundry.app.solidification_rows import casting_size_m
from mrfoundry.app.solver_process import JobReport
from mrfoundry.core.materials import ResolvedMaterial, ScalarProperty, TableProperty
from mrfoundry.mesh import MaterialDomain, OpenTop
from mrfoundry.project import LoadedProject, MoldOrientation
from mrfoundry.workflow import MissingInputsError, PreparedSolidification
from mrfoundry.workflow.solidification import SpacingSource

__all__ = [
    "ALLOY",
    "SAND",
    "MaterialValues",
    "PreparedValues",
    "PropertyValues",
    "SimulatedCasting",
    "SolidificationPreview",
    "StartTemperature",
    "UpDirection",
    "simulated_casting",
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
class StartTemperature:
    """A temperature at the start of the run.

    Attributes:
        value_k: the value.
        source_keys: its sources; empty when it has none.
        from_profile: it comes from the foundry profile and not from the input file.
    """

    value_k: float
    source_keys: tuple[str, ...]
    from_profile: bool


@dataclass(frozen=True)
class UpDirection:
    """The direction that is up in a run with an open top. It decides which surface is open.

    Attributes:
        axis: its axis in the model (0 = x, 1 = y, 2 = z).
        upwards: up is the positive direction of that axis.
        from_input_file: it comes from the input file; otherwise it is the mold top of the project.
    """

    axis: int
    upwards: bool
    from_input_file: bool


@dataclass(frozen=True)
class PreparedValues:
    """What is known only when no input is missing.

    Attributes:
        pour: the pouring temperature.
        mold: the temperature of the mold.
        casting_size_m: size of the casting in voxels along x, y and z.
        casting_volume_m3: volume of the voxels of the casting.
        counted_volume_m3: volume of the casting that the run counts; the same when it counts whole
            voxels.
        model_volume_m3: volume of the casting model; ``None`` when it is not known.
        spacing_m: size of a voxel along x, y and z.
        spacing_source: what set that size.
        materials: the values of the materials on the grid and of the contacts there.
        up: the direction that is up; ``None`` without an open top, where it changes nothing.
    """

    pour: StartTemperature
    mold: StartTemperature
    casting_size_m: tuple[float, float, float]
    casting_volume_m3: float
    counted_volume_m3: float
    model_volume_m3: float | None
    spacing_m: tuple[float, float, float]
    spacing_source: SpacingSource
    materials: tuple[MaterialValues, ...]
    up: UpDirection | None


@dataclass(frozen=True)
class SimulatedCasting:
    """What a run takes from a project; equal for two projects that give the same run.

    Attributes:
        model_sha256: the hash of the casting model; ``None`` without one.
        original_units: the length unit of the model.
        scale_to_m: the factor from that unit to meters.
        mold_orientation: the mold top.
        alloy_id: the alloy.
    """

    model_sha256: str | None = None
    original_units: str | None = None
    scale_to_m: float | None = None
    mold_orientation: MoldOrientation | None = None
    alloy_id: str | None = None


def simulated_casting(loaded: LoadedProject) -> SimulatedCasting:
    """What a run takes from ``loaded``: not its times, its parting plane and its analyses."""
    alloy_id, model = loaded.project.alloy_id, loaded.project.casting_model
    if model is None:
        return SimulatedCasting(alloy_id=alloy_id)
    content = loaded.files.get(model.path)
    return SimulatedCasting(
        model_sha256=None if content is None else hashlib.sha256(content).hexdigest(),
        original_units=model.original_units,
        scale_to_m=model.scale_to_m,
        mold_orientation=model.mold_orientation,
        alloy_id=alloy_id,
    )


@dataclass(frozen=True)
class SolidificationPreview:
    """What is known before a run.

    Attributes:
        estimate: the estimate, with its warnings and the missing inputs.
        given: the content of the input file.
        body_sizes_m: the size along x, y and z of each body in ``given.bodies``.
        prepared: the rest; ``None`` when inputs are missing.
        casting: what was read from the project.
        project: the project that was read, without its files.
        preparation_s: wall-clock time of reading the files and preparing the model, without the
            start of the child process. A run does the same again before its first time step, and
            ``estimate`` does not count it. ``None`` when inputs are missing.
    """

    estimate: SolidificationEstimate
    given: SolidificationInputFile
    body_sizes_m: tuple[tuple[float, float, float], ...]
    prepared: PreparedValues | None
    casting: SimulatedCasting
    project: LoadedProject
    preparation_s: float | None


def solidification_preview_job(
    request: SolidificationRequest, results: Path | None = None
) -> ChildJob[SolidificationPreview]:
    """The estimate of ``request`` with its inputs and materials, as a job in a child process.

    With ``results``, the job first refuses a place where a run could not write its results file,
    with the errors of the run. A file that is there is no error: whether it may be replaced is for
    the user to say.
    """
    place = None if results is None else results.absolute()
    return ChildJob(_preview_job, (request, _temporary_folder(), place), _unchanged)


def _unchanged(received: SolidificationPreview) -> SolidificationPreview:
    return received


# --- in the child ---------------------------------------------------------------------------


def _preview_job(
    report: JobReport,
    request: SolidificationRequest,
    temporary_folder: str | None,
    results: Path | None = None,
) -> SolidificationPreview:
    # As in the estimate job: a cancel must not leave the unpacked casting model behind.
    tempfile.tempdir = temporary_folder
    _name_temporary_paths(report, request.project)
    if results is not None:
        # The files of the bodies are not known yet; the run refuses to replace one.
        _require_results_place(report, request, results, (), overwrite=True)

    start_s = time.perf_counter()
    read = _read(request, report)
    warnings = read.bodies.warnings
    prepared: PreparedSolidification | None = None
    preparation_s: float | None = None
    missing = missing_inputs(
        read.project,
        read.given,
        read.bodies.bodies,
        registry=read.registry,
        resolver=read.resolver,
    )
    if not missing:
        try:
            prepared = _prepare(request, read, report)
        except MissingInputsError as error:  # a contact, which only the grid shows
            missing = error.missing
        else:
            preparation_s = time.perf_counter() - start_s
            warnings = (*warnings, *prepared.warnings)
    values = None
    if prepared is not None:
        assert read.resolver is not None  # without one, the materials are missing
        assert read.resolver.materials is not None  # the same
        domain = prepared.domain.domain
        pour, mold = (
            StartTemperature(used.value_k, tuple(used.source_keys), used.origin == "profile")
            for used in (prepared._pour, prepared._mold)
        )
        values = PreparedValues(
            pour=pour,
            mold=mold,
            casting_size_m=casting_size_m(domain),
            casting_volume_m3=prepared.casting_voxel_volume_m3,
            counted_volume_m3=prepared.casting_volume_m3,
            model_volume_m3=prepared.model_volume_m3,
            spacing_m=domain.spacing_m,
            spacing_source=prepared.spacing_source,
            materials=_materials(read.given, domain, read.resolver.materials),
            up=_up(read.given, prepared.domain.open_tops),
        )
    return SolidificationPreview(
        estimate=SolidificationEstimate(
            request=request,
            estimate=None if prepared is None else prepared.estimate,
            warnings=warnings,
            missing=missing,
            stop_when_solid=read.given.stop_when_solid,
            hashes=read.hashes,
        ),
        given=read.given,
        body_sizes_m=tuple(_size_m(body.surface_mesh.extent_m) for body in read.bodies.bodies),
        prepared=values,
        casting=simulated_casting(read.project),
        project=replace(read.project, files={}),
        preparation_s=preparation_s,
    )


def _size_m(extent_m: Iterable[float]) -> tuple[float, float, float]:
    x, y, z = (float(length) for length in extent_m)
    return x, y, z


def _up(given: SolidificationInputFile, open_tops: Sequence[OpenTop]) -> UpDirection | None:
    """The direction that is up and its source, as :func:`~.cli_solidify.input_lines` tells them."""
    if not open_tops:
        return None
    first = open_tops[0]  # up is the same for all of them
    return UpDirection(first.axis, first.upwards, from_input_file=given.up is not None)


def _materials(
    given: SolidificationInputFile,
    domain: MaterialDomain,
    materials: Mapping[str, ResolvedMaterial],
) -> tuple[MaterialValues, ...]:
    """The alloy, the sand and the materials of the bodies, then the contacts of the alloy.

    The same choice as :func:`mrfoundry.app.cli_solidify.material_lines`, which makes texts.
    """
    present = [entry for entry in domain.table.entries if domain.cells_of(entry.material_id)]
    metals = [entry for entry in present if entry.category.is_metal]
    molds = [entry for entry in present if not entry.category.is_metal]
    alloy_id = metals[0].material  # all metal is one alloy
    uses: dict[str, list[str]] = {alloy_id: [ALLOY]}
    # The roles are those of the inputs: in the domain a core is sand.
    for name, use in (
        (given.sand_material, SAND),
        *((body.material, body.role.value) for body in given.bodies),
    ):
        if (
            name is not None
            and any(mold.material == name for mold in molds)
            and use not in uses.setdefault(name, [])
        ):
            uses[name].append(use)
    touching = {
        mold.material
        for mold in molds
        if any(domain.face_area_m2(metal.material_id, mold.material_id) > 0.0 for metal in metals)
    }
    return (
        *(MaterialValues(name, tuple(use), _values(materials[name])) for name, use in uses.items()),
        *(
            MaterialValues(name, (), _values(contact))
            for name in uses
            if name in touching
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
