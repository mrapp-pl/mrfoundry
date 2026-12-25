"""Solidification simulation on the voxel grid with the enthalpy method (ADR 0014).

:func:`simulate_solidification` is the entry point: it takes the casting and mold domain of
``mrfoundry.mesh``, the resolved materials of ``mrfoundry.core`` and the conditions of the run,
and returns the temperatures, the solidification times and the warnings.
:func:`save_solidification_result` writes that result to a file and
:func:`load_solidification_result` reads it back. The package sits beside ``mrfoundry.analysis``
in the layers.
"""

from mrfoundry.solid.conditions import (
    DEFAULT_SAFETY_FACTOR,
    Adiabatic,
    Convection,
    InstantFill,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SymmetryPlane,
    Thermocouple,
)
from mrfoundry.solid.conduction import ConductionProblem
from mrfoundry.solid.enthalpy import EnthalpyTable, build_enthalpy_table
from mrfoundry.solid.grid_check import MIN_HEATED_LAYER_VOXELS, MIN_HEATED_METAL_LAYER_VOXELS
from mrfoundry.solid.liquid_regions import (
    Isolation,
    IsolationCause,
    LastToFreeze,
    LiquidRegion,
    LiquidRegions,
    LiquidRegionsResult,
    RegionEnd,
    RegionOrigin,
    RegionSplit,
)
from mrfoundry.solid.native_step import NativeUpdateStep
from mrfoundry.solid.niyama import (
    EvaluationSolidFraction,
    EvaluationTemperature,
    Niyama,
    NiyamaResult,
)
from mrfoundry.solid.observers import (
    ObservedRun,
    ObservedStep,
    ObserverReport,
    StepObserver,
)
from mrfoundry.solid.result import (
    OutputState,
    SolidificationResult,
    ThermocoupleRecord,
    TimeStepRecord,
)
from mrfoundry.solid.results_file import (
    DEFAULT_MAX_RESULTS_BYTES,
    MAX_JSON_BYTES,
    RESULTS_FORMAT_VERSION,
    CorruptedResultsFileError,
    NewerResultsVersionError,
    ResultsFileError,
    ResultsFileTooLargeError,
    UnsupportedResultsVersionError,
    load_solidification_result,
    save_solidification_result,
)
from mrfoundry.solid.results_xdmf import save_xdmf_description
from mrfoundry.solid.solid_fraction import (
    mass_from_volume_solid_fraction,
    volume_from_mass_solid_fraction,
)
from mrfoundry.solid.solver import (
    BOX_HEATING_TOLERANCE,
    SIDE_HEAT_TOLERANCE,
    simulate_solidification,
)
from mrfoundry.solid.update_step import (
    NumpyUpdateStep,
    ThermalState,
    UpdateStep,
    UpdateStepFactory,
)

__all__ = [
    "BOX_HEATING_TOLERANCE",
    "DEFAULT_MAX_RESULTS_BYTES",
    "DEFAULT_SAFETY_FACTOR",
    "MAX_JSON_BYTES",
    "MIN_HEATED_LAYER_VOXELS",
    "MIN_HEATED_METAL_LAYER_VOXELS",
    "RESULTS_FORMAT_VERSION",
    "SIDE_HEAT_TOLERANCE",
    "Adiabatic",
    "ConductionProblem",
    "Convection",
    "CorruptedResultsFileError",
    "EnthalpyTable",
    "EvaluationSolidFraction",
    "EvaluationTemperature",
    "InstantFill",
    "Isolation",
    "IsolationCause",
    "LastToFreeze",
    "LiquidRegion",
    "LiquidRegions",
    "LiquidRegionsResult",
    "NativeUpdateStep",
    "NewerResultsVersionError",
    "Niyama",
    "NiyamaResult",
    "NumpyUpdateStep",
    "ObservedRun",
    "ObservedStep",
    "ObserverReport",
    "OuterCondition",
    "OuterConditions",
    "OutputState",
    "PrescribedTemperature",
    "RegionEnd",
    "RegionOrigin",
    "RegionSplit",
    "ResultsFileError",
    "ResultsFileTooLargeError",
    "RunSettings",
    "Side",
    "SolidificationResult",
    "StepObserver",
    "SymmetryPlane",
    "ThermalState",
    "Thermocouple",
    "ThermocoupleRecord",
    "TimeStepRecord",
    "UnsupportedResultsVersionError",
    "UpdateStep",
    "UpdateStepFactory",
    "build_enthalpy_table",
    "load_solidification_result",
    "mass_from_volume_solid_fraction",
    "save_solidification_result",
    "save_xdmf_description",
    "simulate_solidification",
    "volume_from_mass_solid_fraction",
]
