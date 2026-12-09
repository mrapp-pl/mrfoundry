"""The failure branches of the smoke test's Qt-free checks, reached by substitution (G5).

The checks import their collaborators inside the function, so the tests replace the
attribute on the source module; nothing is computed for real on the failing paths.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from mrfoundry.app import smoke_test
from mrfoundry.app.smoke_test import _Log


def _log() -> _Log:
    return _Log(io.StringIO())


def _patch_demo_analysis(
    monkeypatch: pytest.MonkeyPatch, *, inside_count: int, max_distance_m: float
) -> None:
    import mrfoundry.app.field_analysis as field_analysis
    import mrfoundry.app.main_window as main_window
    import mrfoundry.workflow as workflow

    result = SimpleNamespace(
        analysis=SimpleNamespace(
            grid=SimpleNamespace(
                inside_count=inside_count, shape=(1, 1, 1), spacing_m=(0.001, 0.001, 0.001)
            ),
            max_distance_m=max_distance_m,
        ),
        total_time_s=0.0,
        warnings=[],
    )
    monkeypatch.setattr(main_window, "demo_solid", lambda: None)
    monkeypatch.setattr(field_analysis, "surface_mesh_from_polydata", lambda _solid: object())
    monkeypatch.setattr(workflow, "analyze_casting_model", lambda _mesh: result)


@pytest.mark.parametrize(("inside_count", "max_distance_m"), [(0, 0.01), (5, 0.0)])
def test_an_empty_distance_field_fails_the_analysis_check(
    monkeypatch: pytest.MonkeyPatch, inside_count: int, max_distance_m: float
) -> None:
    _patch_demo_analysis(monkeypatch, inside_count=inside_count, max_distance_m=max_distance_m)
    with pytest.raises(RuntimeError, match="empty distance field"):
        smoke_test._check_analysis(_log())


def test_a_hot_spot_step_without_zones_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.workflow as workflow

    monkeypatch.setattr(
        workflow, "analyze_hot_spots", lambda _result, _mesh: SimpleNamespace(zones=[])
    )
    demo = SimpleNamespace(result=object(), mesh=object())
    with pytest.raises(RuntimeError, match="found no zone"):
        smoke_test._check_hot_spots(demo, _log())  # type: ignore[arg-type]


def test_a_missing_refs_bib_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import mrfoundry.app.source_keys as source_keys

    missing = tmp_path / "refs.bib"
    monkeypatch.setattr(source_keys, "refs_bib_path", lambda: missing)
    with pytest.raises(RuntimeError, match=r"refs.bib missing from the bundle"):
        smoke_test._check_refs_bib(_log())


def test_a_missing_user_guide_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import mrfoundry.app.help_viewer as help_viewer

    monkeypatch.setattr(help_viewer, "user_guide_dir", lambda: tmp_path / "docs/user")
    with pytest.raises(RuntimeError, match=r"user guide missing from the bundle"):
        smoke_test._check_user_guide(_log())


def test_a_user_guide_without_a_linked_page_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import mrfoundry.app.help_viewer as help_viewer

    (tmp_path / "README.md").write_text(
        "# User guide\n\n- [Getting started](getting-started.md)\n", encoding="utf-8"
    )
    monkeypatch.setattr(help_viewer, "user_guide_dir", lambda: tmp_path)
    with pytest.raises(RuntimeError, match=r"user guide pages missing.*getting-started\.md"):
        smoke_test._check_user_guide(_log())


def test_the_repository_user_guide_passes_and_is_logged() -> None:
    stream = io.StringIO()
    smoke_test._check_user_guide(_Log(stream))
    assert "user guide: " in stream.getvalue()
    assert "index README.md" in stream.getvalue()


def test_an_invalid_step_solid_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.cad as cad

    monkeypatch.setattr(cad, "is_valid", lambda _shape: False)
    with pytest.raises(RuntimeError, match="not valid"):
        smoke_test._check_step(_log())


def test_a_volume_change_in_the_step_round_trip_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.cad as cad

    volumes = iter([1.0, 2.0])  # written, then read back
    monkeypatch.setattr(cad, "volume_m3", lambda _shape: next(volumes))
    with pytest.raises(RuntimeError, match="changed the volume"):
        smoke_test._check_step(_log())


def test_an_empty_imported_mesh_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.workflow as workflow

    imported = SimpleNamespace(mesh=SimpleNamespace(faces=[]))
    monkeypatch.setattr(workflow, "import_casting_model", lambda *_a, **_k: imported)
    with pytest.raises(RuntimeError, match="empty surface mesh"):
        smoke_test._check_step(_log())
