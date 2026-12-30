"""The alloys a project can choose from (workflow step 4), without a GUI.

The alloys come from a :class:`~mrfoundry.core.materials.MaterialRegistry`: the public material
layer (``data/materials``) with an optional user/foundry layer on top, either the ``materials/``
of a foundry profile (:attr:`mrfoundry.core.profile.Profile.materials`) or a materials directory
given directly. This module only reads what the registry holds: it lists the materials of kind
``alloy`` with their id, family, confidence and sources as the registry gives them, and checks
that an id names one of them. It never adds, guesses or computes a material or a value.

``mrf set-alloy`` (:mod:`mrfoundry.app.cli_project_edit`) uses it to store the chosen id in
the project's ``alloy_id``. The module imports neither Qt nor VTK.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from mrfoundry.core.constants import Confidence
from mrfoundry.core.materials import (
    AlloyFamily,
    Layer,
    MaterialKind,
    MaterialRegistry,
    Origin,
    ResolvedMaterial,
    load_materials,
)
from mrfoundry.core.profile import load_profile

__all__ = [
    "AlloyChoice",
    "UnknownAlloyError",
    "alloy_choice",
    "available_alloys",
    "load_alloy_registry",
    "require_alloy",
]


class UnknownAlloyError(ValueError):
    """An alloy id that is not an alloy in the loaded materials."""


@dataclass(frozen=True)
class AlloyChoice:
    """One alloy of a material registry, as the registry gives it.

    ``confidence`` is :meth:`ResolvedMaterial.confidence` (the lowest confidence of the resolved
    entries), or ``None`` for an alloy without entries. ``layers`` are the layers the resolved
    entries come from, ``origins`` their origins, ``source_keys`` the BibTeX keys they cite, and
    ``needs_source`` tells whether an entry's source is still ``TODO(source)``.
    """

    alloy_id: str
    family: AlloyFamily | None
    description: str
    confidence: Confidence | None
    layers: tuple[Layer, ...]
    origins: tuple[Origin, ...]
    source_keys: tuple[str, ...]
    needs_source: bool


def alloy_choice(material: ResolvedMaterial) -> AlloyChoice:
    """The :class:`AlloyChoice` of a resolved alloy.

    Raises:
        UnknownAlloyError: if the material is not of kind ``alloy``.
    """
    if material.material.kind is not MaterialKind.ALLOY:
        raise UnknownAlloyError(
            f"{material.id!r} is a {material.material.kind} material, not an alloy"
        )
    resolved = tuple(material.entries.values())
    return AlloyChoice(
        alloy_id=material.id,
        family=material.material.family,
        description=material.material.description,
        confidence=material.confidence() if resolved else None,
        layers=tuple(layer for layer in Layer if any(r.layer is layer for r in resolved)),
        origins=tuple(
            origin for origin in Origin if any(r.entry.origin is origin for r in resolved)
        ),
        source_keys=tuple(sorted({key for r in resolved for key in r.entry.source_keys})),
        needs_source=any(r.entry.needs_source for r in resolved),
    )


def available_alloys(registry: Mapping[str, ResolvedMaterial]) -> tuple[AlloyChoice, ...]:
    """Every alloy of the registry, sorted by id; molds and interfaces are left out."""
    return tuple(
        alloy_choice(registry[material_id])
        for material_id in sorted(registry)
        if registry[material_id].material.kind is MaterialKind.ALLOY
    )


def require_alloy(registry: Mapping[str, ResolvedMaterial], alloy_id: str) -> AlloyChoice:
    """The alloy ``alloy_id`` of the registry.

    Raises:
        UnknownAlloyError: if the registry has no material ``alloy_id`` or it is not an alloy.
            The message names the alloys that are available.
    """
    material = registry.get(alloy_id)
    if material is None or material.material.kind is not MaterialKind.ALLOY:
        ids = ", ".join(choice.alloy_id for choice in available_alloys(registry)) or "none"
        what = "is not an alloy" if material is not None else "is not"
        raise UnknownAlloyError(
            f"{alloy_id!r} {what} in the loaded materials; available alloys: {ids}"
        )
    return alloy_choice(material)


def load_alloy_registry(
    public_materials_dir: Path,
    *,
    profile_dir: Path | None = None,
    materials_dir: Path | None = None,
) -> MaterialRegistry:
    """Load the materials to choose an alloy from: the public layer and at most one user layer.

    With ``profile_dir`` the profile is loaded (:func:`~mrfoundry.core.profile.load_profile`,
    which also checks its manifest and content hash) and its :attr:`Profile.materials` is used.
    The manifest is not returned, so a draft profile gives no warning here: a caller that must
    warn about a draft (``mrf set-alloy``) loads the profile itself.
    With ``materials_dir`` that directory is the user layer. With neither, the public layer alone.

    Raises:
        ValueError: if both ``profile_dir`` and ``materials_dir`` are given.
        mrfoundry.core.profile.ProfileLoadError: if the profile does not load.
        mrfoundry.core.materials.MaterialLoadError: if the materials do not load.
    """
    if profile_dir is not None and materials_dir is not None:
        raise ValueError("give a profile or a materials directory, not both")
    if profile_dir is not None:
        return load_profile(profile_dir, public_materials_dir=public_materials_dir).materials
    return load_materials(public_materials_dir, materials_dir)
