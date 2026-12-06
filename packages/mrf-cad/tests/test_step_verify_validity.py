"""verify_step_file reports a read-back shape that fails the OCCT validity check."""

from pathlib import Path

import pytest

from mrfoundry.cad import (
    StepVerificationError,
    make_box_with_cylinder,
    step_io,
    verify_step_file,
    write_step,
)


def test_verify_step_file_reports_invalid_read_back_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "part.step"
    write_step(make_box_with_cylinder(), path)
    monkeypatch.setattr(step_io, "is_valid", lambda _shape: False)

    with pytest.raises(StepVerificationError, match="BRepCheck_Analyzer"):
        verify_step_file(make_box_with_cylinder(), path)
