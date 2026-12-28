"""Every import warning code has a message in the model panel and a Polish translation.

A new ``ImportWarningCode`` without an entry in ``ModelPanel.message_for_code`` would show
only the English text of the import in every language (project rule 11: every warning
is visible in Polish). Mirrors ``test_warning_quantities.py`` for the analysis quantities.
"""

from collections.abc import Callable, Iterator

import pytest
from PySide6.QtCore import QCoreApplication, QTranslator
from PySide6.QtWidgets import QApplication, QWidget

from mrfoundry.app.field_panel import FieldPanel
from mrfoundry.app.languages import translation_binary
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.project import AnalysisWarning

# The codes for which the import skips the overlap check, and the sentence that says so.
_OVERLAPS_SKIPPED = (ImportWarningCode.NOT_WATERTIGHT, ImportWarningCode.INCONSISTENT_WINDING)
_NOT_CHECKED = {
    "en": "If the model has several separate bodies, overlaps between them were not checked.",
    "pl": "Jeśli model ma kilka oddzielnych brył, nie sprawdzono, czy nachodzą na siebie.",
}


@pytest.fixture
def model_panel(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[ModelPanel]:
    panel = ModelPanel()
    yield panel
    dispose_window(qapp, panel)


@pytest.fixture(params=["en", "pl"])
def language(qapp: QApplication, request: pytest.FixtureRequest) -> Iterator[str]:
    """The language the panels translate to during the test."""
    if request.param == "en":
        yield "en"
        return
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        yield "pl"
    finally:
        QCoreApplication.removeTranslator(translator)


@pytest.mark.parametrize("code", list(ImportWarningCode), ids=lambda c: c.value)
def test_every_import_warning_code_has_a_panel_message(
    model_panel: ModelPanel, code: ImportWarningCode
) -> None:
    message = model_panel.message_for_code(code.value)
    assert message, f"no message in ModelPanel.message_for_code for {code.value}"


def test_every_import_warning_code_has_a_polish_translation(model_panel: ModelPanel) -> None:
    english = {code: model_panel.message_for_code(code.value) for code in ImportWarningCode}
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        polish = {code: model_panel.message_for_code(code.value) for code in ImportWarningCode}
    finally:
        QCoreApplication.removeTranslator(translator)
    untranslated = sorted(c.value for c in ImportWarningCode if polish[c] == english[c])
    assert not untranslated, f"no Polish translation for the import warnings {untranslated}"


def test_the_report_sentences_match_the_english_panel_messages(model_panel: ModelPanel) -> None:
    """The HTML report keeps its own copy of the English messages (it imports no Qt)."""
    from mrfoundry.report.html import _IMPORT_WARNING_SENTENCES

    english = {code.value: model_panel.message_for_code(code.value) for code in ImportWarningCode}
    assert dict(_IMPORT_WARNING_SENTENCES) == english


@pytest.mark.parametrize("code", list(ImportWarningCode), ids=lambda c: c.value)
def test_only_the_codes_without_an_overlap_check_say_so_in_the_model_panel(
    model_panel: ModelPanel, language: str, code: ImportWarningCode
) -> None:
    message = model_panel.warning_message(ImportWarning(code, "raw"))
    assert message.endswith(_NOT_CHECKED[language]) == (code in _OVERLAPS_SKIPPED)


@pytest.mark.parametrize("code", _OVERLAPS_SKIPPED, ids=lambda c: c.value)
def test_the_distance_field_panel_says_that_overlaps_were_not_checked(
    model_panel: ModelPanel,
    language: str,
    code: ImportWarningCode,
    qapp: QApplication,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> None:
    field_panel = FieldPanel()
    field_panel.import_warning_text = model_panel.message_for_code  # as MainWindow connects it
    warning = AnalysisWarning(code=code.value, message="raw", quantity="import")
    try:
        assert field_panel.warning_message(warning).endswith(_NOT_CHECKED[language])
    finally:
        dispose_window(qapp, field_panel)
