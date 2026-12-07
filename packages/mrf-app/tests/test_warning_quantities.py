"""Every warning quantity that analysis and mesh code emits has a message in the panel.

The quantity names are read from the ``RuleWarning(quantity=...)`` calls in the source of
``mrfoundry.mesh``, ``mrfoundry.analysis`` and ``mrfoundry.workflow``. A new quantity
without a case in ``FieldPanel.warning_message`` would show only its English message in
every language, so this test fails until it is handled.
"""

import ast
from pathlib import Path
from typing import TYPE_CHECKING

import mrfoundry.analysis
import mrfoundry.mesh
import mrfoundry.workflow
from mrfoundry.project import AnalysisWarning

if TYPE_CHECKING:
    from mrfoundry.app.field_panel import FieldPanel

_PACKAGES = (mrfoundry.mesh, mrfoundry.analysis, mrfoundry.workflow)
_SENTINEL = "ENGLISH MESSAGE OF THE ANALYSIS"


def _package_sources(package: object) -> list[Path]:
    init = getattr(package, "__file__", None)
    assert init is not None
    return sorted(Path(init).resolve().parent.rglob("*.py"))


def _string_constants(tree: ast.Module) -> dict[str, str]:
    constants: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target: ast.expr = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        else:
            continue
        value = node.value
        if (
            isinstance(target, ast.Name)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            constants[target.id] = value.value
    return constants


def _emitted_quantities() -> tuple[set[str], list[str]]:
    """Return the quantity names of all ``RuleWarning`` calls, and the calls it cannot read.

    Direct ``RuleWarning(quantity=...)`` calls are the only way these packages build a
    warning (checked when this test was written): none of them calls
    ``ValidityRange.check``, ``check_range`` or ``Constant.as_result``, which build
    warnings in ``mrfoundry.core``. If one starts to, extend this scan.
    """
    names: set[str] = set()
    unresolved: list[str] = []
    trees = [
        (source, ast.parse(source.read_text(encoding="utf-8"), filename=str(source)))
        for package in _PACKAGES
        for source in _package_sources(package)
    ]
    # A quantity constant may be imported from another scanned module (the workflow reuses
    # the analysis quantities), so module constants are collected across all of them; a
    # name with two different values cannot be resolved this way.
    shared: dict[str, str | None] = {}
    for _source, tree in trees:
        for name, value in _string_constants(tree).items():
            shared[name] = value if shared.get(name, value) == value else None
    for source, tree in trees:
        local = _string_constants(tree)
        constants = {
            **{name: value for name, value in shared.items() if value is not None},
            **local,
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if called != "RuleWarning":
                continue
            quantity = next((k.value for k in node.keywords if k.arg == "quantity"), None)
            if isinstance(quantity, ast.Constant) and isinstance(quantity.value, str):
                names.add(quantity.value)
            elif isinstance(quantity, ast.Name) and quantity.id in constants:
                names.add(constants[quantity.id])
            else:
                unresolved.append(f"{source.name}:{node.lineno}")
    return names, unresolved


def _panel() -> "FieldPanel":
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.field_panel import FieldPanel

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return FieldPanel()


def test_the_scan_reads_every_warning_quantity() -> None:
    names, unresolved = _emitted_quantities()

    # Fails when RuleWarning is built with a quantity that is not a plain string or a
    # module constant: extend the scan, or the test would silently miss that warning.
    assert not unresolved, unresolved
    assert {"spacing_m", "inside_cells", "voxels_across_thinnest_wall"} <= names


def test_every_emitted_quantity_has_a_panel_message() -> None:
    panel = _panel()
    names, _unresolved = _emitted_quantities()
    without_message = []
    for quantity in sorted(names):
        warning = _warning(quantity)
        if panel.warning_message(warning) == _SENTINEL:
            without_message.append(quantity)
    assert not without_message, f"no message in FieldPanel.warning_message for {without_message}"


def _warning(quantity: str) -> AnalysisWarning:
    # A value is given so the cases that need one (spacing, wall counts) can match.
    return AnalysisWarning(
        code="out_of_range", message=_SENTINEL, quantity=quantity, value=1.0, valid_min=1.0
    )


def test_every_emitted_quantity_has_a_polish_translation() -> None:
    """A message that exists but has no entry in the Polish catalog stays English."""
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import translation_binary

    panel = _panel()
    names, _unresolved = _emitted_quantities()
    english = {quantity: panel.warning_message(_warning(quantity)) for quantity in names}
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        polish = {quantity: panel.warning_message(_warning(quantity)) for quantity in names}
    finally:
        QCoreApplication.removeTranslator(translator)
    untranslated = sorted(q for q in names if polish[q] == english[q])
    assert not untranslated, f"no Polish translation for the warning of {untranslated}"


def test_a_coordinate_band_of_123_voxels_has_no_exponent() -> None:
    warning = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="coordinate_band_voxels",
        value=123.4,
        valid_max=0.01,
    )

    message = _panel().warning_message(warning)

    assert "e+" not in message.lower()
    assert "is 123 (more than 0.01), in units of the voxel spacing" in message
    # No plural form of "voxel" depends on the number.
    assert "123 voxel" not in message


def test_a_coordinate_band_just_above_the_limit_differs_from_the_limit() -> None:
    warning = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="coordinate_band_voxels",
        value=0.0101,
        valid_max=0.01,
    )

    assert "is 0.0101 (more than 0.01)" in _panel().warning_message(warning)


def test_a_coordinate_band_barely_above_the_limit_is_not_shown_as_the_limit() -> None:
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import translation_binary

    warning = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="coordinate_band_voxels",
        value=0.010004,
        valid_max=0.01,
    )
    panel = _panel()

    assert "is 0.010004 (more than 0.01)" in panel.warning_message(warning)
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        panel.decimal_point = lambda: ","
        polish = panel.warning_message(warning)
    finally:
        QCoreApplication.removeTranslator(translator)
    assert "0,010004" in polish
    assert "0,0100 " not in polish


def test_an_unknown_quantity_keeps_the_english_message() -> None:
    warning = AnalysisWarning(code="x", message=_SENTINEL, quantity="not_a_quantity", value=1.0)

    assert _panel().warning_message(warning) == _SENTINEL
