"""Computational mesh generation (ADR 0007).

``mrfoundry.mesh`` generates every computational mesh: the voxel grids of the analyses and the
casting and mold domain of the solidification solver
(:mod:`mrfoundry.mesh.material_domain`, ADR 0014). "Mesh" here always means the computational
mesh; a triangulated surface is a *surface mesh* and belongs to ``mrfoundry.geometry``.
"""

from mrfoundry.mesh.alignment import (
    Alignment,
    GridLayout,
    PlanePlacement,
    ReferencePlane,
    layout_voxel_grid,
)
from mrfoundry.mesh.boundary_surface import (
    FaceDirection,
    VoxelBoundarySurface,
    voxel_boundary_surface,
)
from mrfoundry.mesh.errors import CellLimitError, NegativeMaterialError, OpenSurfaceError
from mrfoundry.mesh.fill_check import LocatedFillCheck
from mrfoundry.mesh.generate import (
    DEFAULT_ALIGNMENT,
    MAX_CELLS,
    EstimatePass,
    GeneratedVoxelGrid,
    generate_voxel_grid,
    locate_grid_quality,
)
from mrfoundry.mesh.material_domain import (
    CutFace,
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    MetalInterface,
    OpenTop,
    fitting_spacing_m,
    generate_material_domain,
)
from mrfoundry.mesh.resolution import (
    MIN_VOXELS_ACROSS_WALL,
    WallEstimate,
    estimate_thinnest_wall,
    voxels_across_wall,
)
from mrfoundry.mesh.surface_attribution import SurfaceAttribution, attribute_surface
from mrfoundry.mesh.volume_attribution import (
    VolumeAttribution,
    VolumeFallback,
    VolumeMethod,
    attribute_volume,
)
from mrfoundry.mesh.volume_fractions import CutCellFractions, cut_cell_fractions
from mrfoundry.mesh.voxel_grid import (
    GENERATOR_NAME,
    GENERATOR_VERSION,
    GRID_CHECKS_VERSION,
    VoxelGrid,
    checked_total_volume_m3,
)
from mrfoundry.mesh.voxelization import voxelize
from mrfoundry.mesh.wall_thickness import (
    BetterSpacing,
    FlatWall,
    FlatWalls,
    better_spacing,
    flat_walls,
)

__all__ = [
    "DEFAULT_ALIGNMENT",
    "GENERATOR_NAME",
    "GENERATOR_VERSION",
    "GRID_CHECKS_VERSION",
    "MAX_CELLS",
    "MIN_VOXELS_ACROSS_WALL",
    "Alignment",
    "BetterSpacing",
    "CellLimitError",
    "CutCellFractions",
    "CutFace",
    "DomainBody",
    "EstimatePass",
    "FaceDirection",
    "FlatWall",
    "FlatWalls",
    "GeneratedMaterialDomain",
    "GeneratedVoxelGrid",
    "GridLayout",
    "LocatedFillCheck",
    "MaterialCategory",
    "MaterialDomain",
    "MaterialEntry",
    "MaterialTable",
    "MetalInterface",
    "NegativeMaterialError",
    "OpenSurfaceError",
    "OpenTop",
    "PlanePlacement",
    "ReferencePlane",
    "SurfaceAttribution",
    "VolumeAttribution",
    "VolumeFallback",
    "VolumeMethod",
    "VoxelBoundarySurface",
    "VoxelGrid",
    "WallEstimate",
    "attribute_surface",
    "attribute_volume",
    "better_spacing",
    "checked_total_volume_m3",
    "cut_cell_fractions",
    "estimate_thinnest_wall",
    "fitting_spacing_m",
    "flat_walls",
    "generate_material_domain",
    "generate_voxel_grid",
    "layout_voxel_grid",
    "locate_grid_quality",
    "voxel_boundary_surface",
    "voxelize",
    "voxels_across_wall",
]
