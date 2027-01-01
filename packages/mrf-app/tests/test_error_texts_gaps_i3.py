"""Gaps of ``error_texts.describe_error`` (round 2): the project-file and STEP branches."""

import sys

import pytest

from mrfoundry.app.error_texts import describe_error
from mrfoundry.app.report_export import PdfFontsMissingError
from mrfoundry.project import ArchiveTooLargeError, ProjectFileError, UnsafeArchiveError

pytestmark = pytest.mark.gui


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            UnsafeArchiveError("../x"),
            "The project file contains unsafe paths and was not opened.",
        ),
        (
            ArchiveTooLargeError("big", size_bytes=2, limit_bytes=1),
            "The project would be too large when unpacked.",
        ),
        (ProjectFileError("x"), "The project file could not be read or written."),
        (
            PdfFontsMissingError("x"),
            "The PDF report needs fonts, and this Qt platform has none installed.",
        ),
        (Exception("x"), "An unexpected error occurred."),
    ],
)
def test_describe_error_texts(error: BaseException, text: str, qapp: object) -> None:
    assert describe_error(error) == text


def test_step_errors_have_their_own_texts(qapp: object) -> None:
    from mrfoundry.app import step_export

    assert describe_error(step_export.StepError("x")) == (
        "The STEP solid could not be read or written."
    )


def test_step_error_is_not_described_when_step_export_was_never_imported(
    monkeypatch: pytest.MonkeyPatch, qapp: object
) -> None:
    from mrfoundry.app import step_export

    monkeypatch.delitem(sys.modules, "mrfoundry.app.step_export")
    # Without the module no error can come from it: the generic RuntimeError text is used.
    assert describe_error(step_export.StepError("x")) == "An internal error occurred."
