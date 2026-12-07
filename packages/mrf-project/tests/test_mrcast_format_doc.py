"""Keep ``docs/mrcast-format.md`` in step with the project models."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CasterRemark,
    CastingModelRef,
    FeedingZonesRecord,
    HotSpotRecord,
    ModulusRecord,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
    ProvenanceStep,
    ZoneConnectionRecord,
)

DOC = Path(__file__).resolve().parents[3] / "docs" / "mrcast-format.md"
MODELS: list[type[BaseModel]] = [
    Project,
    CasterRemark,
    CastingModelRef,
    MoldOrientation,
    PartingPlane,
    AnalysisRecord,
    AnalysisInputRef,
    AnalysisWarning,
    ModulusRecord,
    FeedingZonesRecord,
    HotSpotRecord,
    ZoneConnectionRecord,
    Provenance,
    ProvenanceStep,
]


@pytest.fixture(scope="module")
def doc_text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_doc_mentions_current_schema_version(doc_text: str) -> None:
    assert f"schema version {CURRENT_SCHEMA_VERSION}" in doc_text


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__name__)
def test_doc_lists_every_model_and_field(model: type[BaseModel], doc_text: str) -> None:
    assert f"`{model.__name__}`" in doc_text
    missing = [name for name in model.model_fields if f"`{name}`" not in doc_text]
    assert not missing, f"{model.__name__} fields missing from {DOC.name}: {missing}"
