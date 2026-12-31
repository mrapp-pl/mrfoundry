"""From the domain, the materials and the conditions to the conduction problem (ADR 0014).

Everything that can be wrong with the inputs of a run is found here, before the first step:

* a material the domain uses is missing, or is not an alloy (metal) or a mold material (mold);
* a property is missing: the heat transfer coefficient of an alloy and mold pair that touches
  in the domain has no default;
* the metal is not poured above its liquidus;
* a table does not cover the temperature range of the run. The range goes from the lowest to
  the highest initial or outer temperature. No cell leaves it (step limit,
  :mod:`mrfoundry.solid.conduction`), so this one check replaces every later one;
* an open metal surface has no condition.

The same lowest temperature tells whether the metal can become solid at all; if not, the run has a
warning (:data:`COLDEST_TEMPERATURE_QUANTITY`).

Not decided yet, and therefore refused: a heat transfer coefficient given as a table over
temperature. The materials format does not say yet which temperature its axis means, that of
the casting surface, of the mold surface or of the contact (TODO(source), issue #720).
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.constants import is_placeholder_key
from mrfoundry.core.materials import (
    AlloyFamily,
    MaterialKind,
    ResolvedEntry,
    ResolvedMaterial,
    ScalarProperty,
    TableProperty,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain
from mrfoundry.mesh.contact_area import ContactAreaFactors
from mrfoundry.mesh.metal_contents import MetalContents
from mrfoundry.solid.conditions import (
    Adiabatic,
    Convection,
    InstantFill,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    Side,
    SymmetryPlane,
)
from mrfoundry.solid.conduction import (
    AXES,
    ConductionProblem,
    ConductivityTable,
    OuterFaces,
    lower_cells,
    upper_cells,
)
from mrfoundry.solid.enthalpy import EnthalpyTable, build_enthalpy_table

__all__ = [
    "ALLOY_FAMILY_QUANTITY",
    "COLDEST_TEMPERATURE_QUANTITY",
    "MOISTURE_QUANTITY",
    "OPEN_METAL_QUANTITY",
    "SLEEVE_HEAT_QUANTITY",
    "SOLID_FRACTION_QUANTITY",
    "RunSetup",
    "set_up_run",
]

ALLOY_FAMILY_QUANTITY: Final = "solidification_alloy_family"
"""Quantity of the warning that the alloy is not of the family the method is set up for."""

SOLID_FRACTION_QUANTITY: Final = "solid_fraction"
"""Quantity of the warning that the alloy has no solid fraction to report."""

COLDEST_TEMPERATURE_QUANTITY: Final = "coldest_temperature_k"
"""Quantity of the warning that nothing in the run is cold enough for the metal to become solid."""

MOISTURE_QUANTITY: Final = "sand_moisture_evaporation_heat"
"""Quantity of the warning that the evaporation of moisture is not modeled."""

SLEEVE_HEAT_QUANTITY: Final = "sleeve_reaction_heat"
"""Quantity of the warning that sleeves release no heat."""

OPEN_METAL_QUANTITY: Final = "open_metal_surface_area_m2"
"""Quantity of the warning that covers of open metal surfaces are not modeled."""

_CONDUCTIVITY: Final = "thermal_conductivity_w_per_m_k"
_HEAT_TRANSFER: Final = "heat_transfer_coefficient_w_per_m2_k"
_LIQUIDUS: Final = "liquidus_temperature_k"
_SOLIDUS: Final = "solidus_temperature_k"
_DENSITY_TABLE: Final = "density_kg_per_m3"
_MOISTURE: Final = "moisture_mass_fraction"

_ROUNDING_RTOL: Final = 1e-9
"""Relative difference of two temperatures that is only rounding. A numerical parameter."""

type IndexArray = NDArray[np.intp]


@dataclass(frozen=True, eq=False)
class RunSetup:
    """A checked run, ready for the first step.

    Attributes:
        problem: the conduction problem.
        metal_table: the enthalpy curve of the alloy.
        initial_enthalpy_j_per_m3: enthalpy per material ID at time zero.
        initial_temperature_k: temperature per material ID at time zero.
        materials: the materials used, by id, interfaces included.
        outer_mold_cells: flat indices of the mold cells with an outer face, other than one on
            a symmetry plane or toward the shaft above an open metal surface.
        outer_mold_faces: the faces of those cells that let heat pass, without those left out.
        warnings: warnings of the inputs.
        source_keys: BibTeX keys of the properties used.
    """

    problem: ConductionProblem
    metal_table: EnthalpyTable
    initial_enthalpy_j_per_m3: Mapping[int, float]
    initial_temperature_k: Mapping[int, float]
    materials: Mapping[str, ResolvedMaterial]
    outer_mold_cells: IndexArray
    outer_mold_faces: tuple[OuterFaces, ...]
    warnings: tuple[RuleWarning, ...]
    source_keys: tuple[str, ...]


def set_up_run(
    domain: MaterialDomain,
    materials: Mapping[str, ResolvedMaterial],
    initial: InstantFill,
    outer: OuterConditions,
    mold_end: Side | None = None,
    contact_area: ContactAreaFactors | None = None,
    metal_contents: MetalContents | None = None,
) -> RunSetup:
    """Check the inputs of a run and build its conduction problem.

    ``mold_end`` is a side where the real mold ends, so that its cells may get warm.
    ``contact_area`` holds the factors of the contact conductance on curved and oblique walls.

    Raises:
        ValueError: for any input the run cannot use (module docstring).
    """
    present = [entry for entry in domain.table.entries if domain.cells_of(entry.material_id)]
    if not any(entry.category.is_metal for entry in present):
        raise ValueError("the domain has no metal cell, so there is nothing to solidify")
    used = {
        entry.material: _material(materials, entry.material, metal=entry.category.is_metal)
        for entry in present
    }
    alloy = next(used[entry.material] for entry in present if entry.category.is_metal)
    tables = {name: build_enthalpy_table(material) for name, material in used.items()}
    notes = _Notes()
    _require_liquid(alloy, tables[alloy.id], initial.pour_temperature_k, notes)
    for name, material in used.items():
        notes.add(tables[name].warnings, tables[name].source_keys)
        notes.use(name, _require(material, _CONDUCTIVITY))
    contact = np.zeros((domain.table.entries[-1].material_id + 1,) * 2, dtype=np.float64)
    contact[0, :] = contact[:, 0] = np.inf
    for metal in (entry for entry in present if entry.category.is_metal):
        for mold in (entry for entry in present if not entry.category.is_metal):
            if domain.face_area_m2(metal.material_id, mold.material_id) == 0.0:
                continue
            interface, entry = _interface(materials, alloy.id, mold.material)
            used[interface.id] = interface
            notes.use(interface.id, entry)
            resistance = 1.0 / _scalar_coefficient(interface.id, entry)
            contact[metal.material_id, mold.material_id] = resistance
            contact[mold.material_id, metal.material_id] = resistance

    faces, outer_mold_cells, outer_mold_faces, open_metal_m2 = _outer_faces(
        domain, outer, notes, mold_end
    )
    start_k = {
        entry.material_id: (
            initial.pour_temperature_k if entry.category.is_metal else initial.mold_temperature_k
        )
        for entry in present
    }
    temperatures = [*start_k.values(), *(group.temperature_k for group in faces)]
    range_k = (min(temperatures), max(temperatures))
    for name, table in tables.items():
        ends = "its enthalpy (range set by {} and {})".format(*table.range_set_by)
        _require_coverage(name, ends, table.temperature_range_k, range_k)
        conductivity = _table(used[name], _CONDUCTIVITY)
        _require_coverage(
            name,
            _CONDUCTIVITY,
            (conductivity.temperature_k[0], conductivity.temperature_k[-1]),
            range_k,
        )

    has_mold = any(not entry.category.is_metal for entry in present)
    mold_k = initial.mold_temperature_k if has_mold else None
    _warn_if_never_solid(notes, alloy, tables[alloy.id], range_k[0], mold_k)
    _add_model_warnings(notes, domain, used, alloy, tables[alloy.id], open_metal_m2)
    by_id = {entry.material_id: entry.material for entry in present}
    return RunSetup(
        problem=ConductionProblem(
            material_ids=domain.material_ids,
            spacing_m=domain.spacing_m,
            enthalpy_tables={number: tables[name] for number, name in by_id.items()},
            conductivity_tables={
                number: _conductivity_table(used[name]) for number, name in by_id.items()
            },
            contact_resistance_m2_k_per_w=contact,
            outer_faces=faces,
            temperature_range_k=range_k,
            contact_area=contact_area,
            metal_contents=metal_contents,
        ),
        metal_table=tables[alloy.id],
        initial_enthalpy_j_per_m3={
            number: float(tables[name].enthalpy_j_per_m3(start_k[number]))
            for number, name in by_id.items()
        },
        initial_temperature_k=start_k,
        materials=used,
        outer_mold_cells=outer_mold_cells,
        outer_mold_faces=outer_mold_faces,
        warnings=tuple(dict.fromkeys(notes.warnings)),
        source_keys=tuple(dict.fromkeys(notes.source_keys)),
    )


class _Notes:
    """Collects the warnings and the sources of the inputs."""

    def __init__(self) -> None:
        self.warnings: list[RuleWarning] = []
        self.source_keys: list[str] = []

    def add(self, warnings: tuple[RuleWarning, ...], source_keys: tuple[str, ...] = ()) -> None:
        self.warnings.extend(warnings)
        self.source_keys.extend(source_keys)

    def use(self, material_id: str, resolved: ResolvedEntry) -> None:
        entry = resolved.entry
        self.add(entry.warnings(material_id=material_id), entry.source_keys)

    def warn(
        self, code: WarningCode, quantity: str, message: str, value: float | None = None
    ) -> None:
        self.add((RuleWarning(code=code, quantity=quantity, message=message, value=value),))


def _material(
    materials: Mapping[str, ResolvedMaterial], name: str, *, metal: bool
) -> ResolvedMaterial:
    material = materials.get(name)
    if material is None:
        raise ValueError(f"the domain uses the material {name!r}, which is not given")
    if material.id != name:
        raise ValueError(f"the material given as {name!r} has the id {material.id!r}")
    wanted = MaterialKind.ALLOY if metal else MaterialKind.MOLD
    if material.material.kind is not wanted:
        raise ValueError(
            f"{name} fills {'metal' if metal else 'mold'} cells, so it must be of the kind "
            f"{wanted.value!r}, not {material.material.kind.value!r}"
        )
    return material


def _entry(material: ResolvedMaterial, prop: str) -> ResolvedEntry | None:
    return next((e for e in material.entries.values() if e.entry.prop == prop), None)


def _require(material: ResolvedMaterial, prop: str) -> ResolvedEntry:
    resolved = _entry(material, prop)
    if resolved is None:
        raise ValueError(f"{material.id} has no {prop}, which the run needs")
    return resolved


def _table(material: ResolvedMaterial, prop: str) -> TableProperty:
    entry = _require(material, prop).entry
    assert isinstance(entry, TableProperty)  # fixed by the property catalog
    return entry


def _conductivity_table(material: ResolvedMaterial) -> ConductivityTable:
    entry = _table(material, _CONDUCTIVITY)
    return ConductivityTable(np.array(entry.temperature_k), np.array(entry.values))


def _require_liquid(
    alloy: ResolvedMaterial, table: EnthalpyTable, pour_k: float, notes: _Notes
) -> None:
    """The metal must start fully liquid, and it must be able to become fully solid."""
    liquid, solid = table.fully_liquid_enthalpy_j_per_m3, table.fully_solid_enthalpy_j_per_m3
    if liquid is None or solid is None:
        raise ValueError(
            f"the solid_fraction table of {alloy.id} must reach both 1 and 0 within the range of "
            "its specific heat; otherwise the time at which a cell is solid is not defined"
        )
    limits = [float(table.temperature_k(liquid))]
    given = _entry(alloy, _LIQUIDUS)
    if given is not None and isinstance(given.entry, ScalarProperty):
        limits.append(given.entry.value)
        notes.use(alloy.id, given)
    if not pour_k > max(limits):
        raise ValueError(
            f"the pouring temperature {pour_k} K must be above the liquidus of {alloy.id}, "
            f"{max(limits)} K"
        )
    for name, what, frozen_by_k in (
        (_LIQUIDUS, "begins", limits[0]),
        (_SOLIDUS, "ends", float(table.temperature_k(solid))),
    ):
        given = _entry(alloy, name)
        if given is None or not isinstance(given.entry, ScalarProperty):
            continue
        # Only rounding is let through. How far the two may differ is an open question of issue
        # #2495.
        # An enthalpy table holds no solid fraction, so there is nothing to compare them with.
        if not math.isclose(given.entry.value, frozen_by_k, rel_tol=_ROUNDING_RTOL):
            notes.warn(
                WarningCode.LOW_CONFIDENCE,
                f"{alloy.id}.{name}",
                f"the {name} of {alloy.id} is {given.entry.value:.10g} K, but in the "
                f"solid_fraction table freezing {what} at {frozen_by_k:.10g} K, a difference of "
                f"{abs(given.entry.value - frozen_by_k):.3g} K; the run uses the table, so its "
                "solidification times are only as good as that",
                given.entry.value,
            )


def _interface(
    materials: Mapping[str, ResolvedMaterial], alloy_id: str, mold_id: str
) -> tuple[ResolvedMaterial, ResolvedEntry]:
    found = [
        material
        for material in materials.values()
        if material.material.kind is MaterialKind.INTERFACE
        and (material.material.alloy_id, material.material.mold_id) == (alloy_id, mold_id)
    ]
    if len(found) != 1:
        what = "no interface is" if not found else f"{len(found)} interfaces are"
        raise ValueError(
            f"{alloy_id} touches {mold_id} in the domain, but {what} given for this pair; its "
            f"{_HEAT_TRANSFER} has no default"
        )
    return found[0], _require(found[0], _HEAT_TRANSFER)


def _scalar_coefficient(interface_id: str, resolved: ResolvedEntry) -> float:
    entry = resolved.entry
    if not isinstance(entry, ScalarProperty):
        raise ValueError(
            f"{interface_id} gives {_HEAT_TRANSFER} as a table over temperature; which "
            "temperature it means is not settled yet (TODO(source), issue #720), so only one "
            "value can be used"
        )
    return entry.value


def _require_coverage(
    name: str, prop: str, table_k: tuple[float, float], run_k: tuple[float, float]
) -> None:
    if not table_k[0] <= run_k[0] <= run_k[1] <= table_k[1]:
        raise ValueError(
            f"the tables of {name} give {prop} from {table_k[0]} to {table_k[1]} K, but the run "
            f"goes from {run_k[0]} to {run_k[1]} K; nothing is extrapolated"
        )


def _outer_layers(
    domain: MaterialDomain, shafts: NDArray[np.bool_]
) -> Iterator[tuple[Side, int, NDArray[np.bool_], NDArray[np.bool_]]]:
    """The cells with an outer face, one mask over all cells per side and direction, and those of
    them whose face is toward one of the ``shafts``."""
    inside = domain.material_ids != 0
    for axis, sides in zip(
        AXES,
        ((Side.X_MIN, Side.X_MAX), (Side.Y_MIN, Side.Y_MAX), (Side.Z_MIN, Side.Z_MAX)),
        strict=True,
    ):
        for side, layer in zip(sides, (0, -1), strict=True):
            mask = np.zeros_like(inside)
            at = tuple(layer if a == axis else slice(None) for a in AXES)
            mask[at] = inside[at]
            yield side, axis, mask, np.zeros_like(inside)
        low, high = lower_cells(axis), upper_cells(axis)
        for own, other in ((low, high), (high, low)):
            mask = np.zeros_like(inside)
            mask[own] = inside[own] & ~inside[other]
            to_shaft = np.zeros_like(inside)
            to_shaft[own] = inside[own] & shafts[other]
            yield Side.OUTSIDE, axis, mask, to_shaft


def _shafts(domain: MaterialDomain, metal: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """The cells outside the domain in a straight line from an open metal face.

    The mold beside such a shaft warms because the metal is near, not because the box is small.
    """
    outside = domain.material_ids == 0
    shafts = np.zeros(domain.shape, dtype=np.bool_)
    if not outside.any():
        return shafts
    for axis in AXES:
        # Views with the axis first; the last assignment goes through to ``shafts``.
        empty, source = np.moveaxis(outside, axis, 0), np.moveaxis(metal, axis, 0)
        result = np.moveaxis(shafts, axis, 0)
        count = len(empty)
        for order in (range(1, count), range(count - 2, -1, -1)):
            back = -order.step
            line = np.zeros(empty.shape[1:], dtype=np.bool_)
            for layer in order:
                line = empty[layer] & (line | source[layer + back])
                result[layer] |= line
    return shafts


def _outer_faces(
    domain: MaterialDomain, outer: OuterConditions, notes: _Notes, mold_end: Side | None
) -> tuple[tuple[OuterFaces, ...], IndexArray, tuple[OuterFaces, ...], float]:
    """The outer faces that let heat pass, the outer mold cells, those of the faces that belong to
    them (both without the shafts and the end of the mold) and the open metal area."""
    metal = domain.mask_of(*(category for category in MaterialCategory if category.is_metal))
    groups: list[OuterFaces] = []
    mold_groups: list[OuterFaces] = []
    outer_mold = np.zeros(domain.shape, dtype=np.bool_)
    shafts = _shafts(domain, metal)
    open_metal_m2 = 0.0
    for side, axis, layer, to_shaft in _outer_layers(domain, shafts):
        area_m2 = domain.cell_volume_m3 / domain.spacing_m[axis]
        for is_metal, mask in ((True, layer & metal), (False, layer & ~metal)):
            cells = np.flatnonzero(mask)
            if not cells.size:
                continue
            condition = outer.of(side, metal=is_metal)
            if condition is None:
                raise ValueError(
                    f"the metal has an open surface on the side {side.value!r}; give a condition "
                    "for it (open_metal or that side), there is no default"
                )
            if isinstance(condition, SymmetryPlane):
                continue  # neither an end of the mold box nor an open metal surface
            box_side = np.zeros_like(mask)
            if is_metal:
                open_metal_m2 += cells.size * area_m2
            elif side is not mold_end:
                box_side = mask & ~to_shaft
                outer_mold |= box_side
            _note_source(condition, notes)
            if not isinstance(condition, Adiabatic):
                groups.append(_faces(cells, axis, condition))
                box_cells = np.flatnonzero(box_side)
                if box_cells.size:
                    mold_groups.append(_faces(box_cells, axis, condition))
    return tuple(groups), np.flatnonzero(outer_mold), tuple(mold_groups), open_metal_m2


def _faces(
    cells: IndexArray, axis: int, condition: PrescribedTemperature | Convection
) -> OuterFaces:
    if isinstance(condition, PrescribedTemperature):
        return OuterFaces(cells, axis, condition.temperature_k, 0.0)
    resistance = 1.0 / condition.heat_transfer_coefficient_w_per_m2_k
    return OuterFaces(cells, axis, condition.environment_temperature_k, resistance)


def _note_source(condition: OuterCondition, notes: _Notes) -> None:
    if isinstance(condition, Convection) and is_placeholder_key(condition.source):
        notes.warn(
            WarningCode.MISSING_SOURCE,
            _HEAT_TRANSFER,
            "the heat transfer coefficient to the environment has no source yet (TODO(source))",
            condition.heat_transfer_coefficient_w_per_m2_k,
        )


def _warn_if_never_solid(
    notes: _Notes,
    alloy: ResolvedMaterial,
    table: EnthalpyTable,
    coldest_k: float,
    mold_k: float | None,
) -> None:
    """The metal cannot become solid when nothing is colder than the end of its freezing (#2842).

    No cell gets colder than the coldest initial or outer temperature (module docstring), so this
    is an exact comparison. Sides that let no heat pass do not count in ``coldest_k``. ``mold_k``
    is ``None`` without mold cells.
    """
    liquid, solid = table.fully_liquid_enthalpy_j_per_m3, table.fully_solid_enthalpy_j_per_m3
    assert liquid is not None  # both checked by _require_liquid
    assert solid is not None
    liquidus_k, solidus_k = float(table.temperature_k(liquid)), float(table.temperature_k(solid))

    def reaches(limit_k: float) -> bool:
        return coldest_k >= limit_k or math.isclose(coldest_k, limit_k, rel_tol=_ROUNDING_RTOL)

    if not reaches(solidus_k):
        return
    if reaches(liquidus_k):
        below, cannot = f"the liquidus of {alloy.id} ({liquidus_k:.10g} K)", "freeze"
    else:
        below = f"the solidus of {alloy.id} ({solidus_k:.10g} K; its liquidus: {liquidus_k:.10g} K)"
        cannot = "become fully solid"
    mold, check = "", "Give"
    if mold_k is not None:
        mold = f"the mold starts at {mold_k:.10g} K, and "
        check = "Check the mold temperature, or give"
    notes.warn(
        WarningCode.OUT_OF_RANGE,
        COLDEST_TEMPERATURE_QUANTITY,
        f"the metal cannot {cannot}, however long the run is: {mold}nothing in the run, the outer "
        f"sides included, is colder than {coldest_k:.10g} K, which is not below {below}. "
        f"{check} an outer side a condition with a lower temperature",
        coldest_k,
    )


def _add_model_warnings(
    notes: _Notes,
    domain: MaterialDomain,
    used: Mapping[str, ResolvedMaterial],
    alloy: ResolvedMaterial,
    metal_table: EnthalpyTable,
    open_metal_m2: float,
) -> None:
    """Warnings about what the run leaves out for these inputs (ADR 0014)."""
    family = alloy.material.family
    if family is not AlloyFamily.CAST_STEEL:
        notes.warn(
            WarningCode.LOW_CONFIDENCE,
            ALLOY_FAMILY_QUANTITY,
            f"{alloy.id} belongs to the family {family}; the solidification simulation is set up "
            "for carbon cast steel first, and any other family has low confidence",
        )
    if metal_table.node_solid_fraction is None:
        notes.warn(
            WarningCode.OUT_OF_RANGE,
            SOLID_FRACTION_QUANTITY,
            f"{alloy.id} is described by an enthalpy table, which holds no solid fraction, so none "
            "is reported; the solidification times are the crossings of its liquidus and solidus",
        )
    for name, material in used.items():
        if _entry(material, _DENSITY_TABLE) is not None:
            notes.warn(
                WarningCode.LOW_CONFIDENCE,
                f"{name}.{_DENSITY_TABLE}",
                f"the density table of {name} is not used: the run takes one constant density, "
                "density_solid_kg_per_m3",
            )
    present = [entry for entry in domain.table.entries if domain.cells_of(entry.material_id)]
    for entry in present:
        name = entry.material
        if entry.category is MaterialCategory.SAND and not _is_dry(used[name], notes):
            notes.warn(
                WarningCode.LOW_CONFIDENCE,
                MOISTURE_QUANTITY,
                f"the heat that evaporates moisture in {name} is not modeled; it counts only if "
                "the specific heat and conductivity tables of the sand include it, which the "
                "materials data does not say",
            )
        if entry.category is MaterialCategory.SLEEVE:
            notes.warn(
                WarningCode.LOW_CONFIDENCE,
                SLEEVE_HEAT_QUANTITY,
                f"the sleeve material {name} releases no heat in this run; if it is exothermic, "
                "the riser freezes later than calculated",
            )
    if open_metal_m2 > 0.0:
        notes.warn(
            WarningCode.LOW_CONFIDENCE,
            OPEN_METAL_QUANTITY,
            f"{open_metal_m2:.6g} m2 of metal surface is open; insulating and exothermic covers "
            "are not modeled, only the condition given for the surface. Radiation is not modeled "
            "either, and it takes much of the heat that hot open metal loses: unless the given "
            "condition includes it, the metal freezes sooner than calculated",
            open_metal_m2,
        )


def _is_dry(sand: ResolvedMaterial, notes: _Notes) -> bool:
    """Whether the sand is stated to hold no moisture at all.

    That statement switches a warning off, so its own warnings and source go into ``notes``.
    """
    moisture = _entry(sand, _MOISTURE)
    if (
        moisture is None
        or not isinstance(moisture.entry, ScalarProperty)
        or moisture.entry.value != 0.0
    ):
        return False
    notes.use(sand.id, moisture)
    return True
