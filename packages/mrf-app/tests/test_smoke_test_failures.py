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


def _bundle_root(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Make the help viewer look for the guide under ``root``, as in the frozen bundle."""
    import sys

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(root), raising=False)


def _copy_user_guide(root: Path) -> Path:
    """Copy the repository's ``docs/user/*.md`` to ``root/docs/user``; return that folder."""
    import shutil

    from mrfoundry.app.help_viewer import USER_GUIDE_RELATIVE_PATH

    source = Path(__file__).resolve().parents[3] / USER_GUIDE_RELATIVE_PATH
    target = root / USER_GUIDE_RELATIVE_PATH
    target.mkdir(parents=True)
    for page in source.glob("*.md"):
        shutil.copy(page, target / page.name)
    return target


def test_a_missing_user_guide_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _bundle_root(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match=r"user guide missing from the bundle"):
        smoke_test._check_user_guide(_log())


def test_a_missing_user_guide_page_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    guide = _copy_user_guide(tmp_path)
    (guide / "getting-started.md").unlink()
    _bundle_root(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match=r"user guide page missing from the bundle: getting"):
        smoke_test._check_user_guide(_log())


def test_a_bundled_user_guide_passes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import io

    _copy_user_guide(tmp_path)
    _bundle_root(monkeypatch, tmp_path)
    stream = io.StringIO()
    smoke_test._check_user_guide(_Log(stream))
    assert "user guide: index loaded, " in stream.getvalue()
