"""The report shows the height of the parting plane with the digits of ``mrf info``.

``mrf-report`` must not import ``mrf-app``, so the rounding exists in both; this compares them.
"""

import random
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.parting_range import parting_height_text
from mrfoundry.project import (
    CastingModelRef,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import render_project_file


@pytest.mark.parametrize(
    "offset_m",
    [12.34567, 1234.56789, 0.0123456, 2.512125, -2.512125, -0.000001, -0.0, 1e-13, 1e297],
)
def test_the_report_shows_the_parting_height_of_mrf_info(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], offset_m: float
) -> None:
    now = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
    model = CastingModelRef(
        path="input/part.stl",
        original_units="mm",
        scale_to_m=1e-3,
        mold_orientation=MoldOrientation.from_axis("+z"),
        parting_plane=PartingPlane(offset_m=offset_m),
    )
    project = Project(name="p", created_at=now, modified_at=now, casting_model=model)
    path = tmp_path / "p.mrcast"
    box = trimesh.creation.box(extents=(0.1, 0.08, 0.05))
    files = {"input/part.stl": cast("bytes", box.export(file_type="stl"))}
    save_project(project, path, files, provenance=Provenance())

    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    line = re.search(r"parting plane: (\S+) mm along", capsys.readouterr().out)
    assert line is not None
    text = line.group(1)
    si = f"{offset_m!r} m"
    assert f'title="{si}">{text} mm</span> from' in render_project_file(path)
    # The PDF report is made from this variant.
    assert f"flat, {text} mm ({si}) from" in render_project_file(path, for_print=True)


def test_the_two_roundings_of_the_parting_height_agree() -> None:
    from mrfoundry.report.html import _parting_height_text

    rng = random.Random(2003)
    offsets_m = [rng.uniform(-1.0, 1.0) * 10.0 ** rng.randint(-14, 16) for _ in range(5000)]
    # Ties and near ties: odd multiples of 0.005 mm.
    offsets_m += [(2 * rng.randint(-(10**6), 10**6) + 1) * 5e-6 for _ in range(5000)]
    differing = [x for x in offsets_m if _parting_height_text(x) != parting_height_text(x)]
    assert differing == []
