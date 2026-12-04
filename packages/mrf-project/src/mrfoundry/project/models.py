"""Pydantic models stored inside a ``.mrcast`` project file.

All quantities are SI. The imported casting model keeps a record of the length
unit it was drawn in and the scale that converts that unit to meters, so the
import can be reproduced. Timestamps are always passed in by the caller; nothing
in this package reads the clock.
"""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from mrfoundry.project.errors import UnsafeArchiveError
from mrfoundry.project.paths import INPUT_DIR, validate_member_name

CURRENT_SCHEMA_VERSION = 1
"""Schema version written by this version of mrFOUNDRY."""

JsonScalar = str | int | float | bool | None


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CastingModelRef(_FrozenModel):
    """Reference to the imported casting model stored under ``input/``."""

    path: str = Field(description="Archive path of the model file, e.g. 'input/part.stl'.")
    original_units: str = Field(
        min_length=1, description="Length unit the model was drawn in, e.g. 'mm'."
    )
    scale_to_m: float = Field(
        gt=0.0, description="Factor that converts the original model units to meters."
    )

    @field_validator("path")
    @classmethod
    def _path_under_input(cls, value: str) -> str:
        try:
            validate_member_name(value)
        except UnsafeArchiveError as exc:
            raise ValueError(str(exc)) from exc
        if value.endswith("/") or not value.startswith(INPUT_DIR):
            msg = f"casting model path must be a file under '{INPUT_DIR}', got {value!r}"
            raise ValueError(msg)
        return value


class Project(_FrozenModel):
    """Content of ``project.json``."""

    schema_version: int = Field(
        default=CURRENT_SCHEMA_VERSION, ge=0, description="Version of the project schema."
    )
    name: str = Field(min_length=1, description="Human-readable project name.")
    units: Literal["SI"] = Field(default="SI", description="Internal unit system.")
    casting_model: CastingModelRef | None = Field(
        default=None, description="The imported casting model, if any."
    )
    alloy_id: str | None = Field(
        default=None, description="Alloy identifier (placeholder until the alloy catalog)."
    )
    created_at: AwareDatetime = Field(description="When the project was created.")
    modified_at: AwareDatetime = Field(description="When the project was last modified.")


class ProvenanceStep(_FrozenModel):
    """One recorded step of the workflow that produced the project content."""

    name: str = Field(min_length=1, description="Step name, e.g. 'import'.")
    timestamp: AwareDatetime = Field(description="When the step ran.")
    parameters: dict[str, JsonScalar] = Field(
        default_factory=dict, description="Scalar parameters the step was called with."
    )
    outputs: list[str] = Field(default_factory=list, description="Archive paths the step produced.")


class Provenance(_FrozenModel):
    """Content of ``provenance.json``."""

    tool_versions: dict[str, str] = Field(
        default_factory=dict, description="Versions of the tools used, by tool name."
    )
    constants_hash: str | None = Field(
        default=None,
        description="Hash of the constants registry (placeholder until the registry exists).",
    )
    steps: list[ProvenanceStep] = Field(
        default_factory=list, description="Workflow steps, in the order they ran."
    )
