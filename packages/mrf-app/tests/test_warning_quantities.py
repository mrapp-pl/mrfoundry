"""Every warning quantity that analysis and mesh code emits has a message in the panel.

The quantity names are read from the ``RuleWarning(quantity=...)`` calls in the source of
``mrfoundry.mesh`` and ``mrfoundry.analysis``. A new quantity without a case in
``FieldPanel.warning_message`` would show only its English message in every language, so
this test fails until it is handled.
"""

import ast
from pathlib import Path
from typing import TYPE_CHECKING

import mrfoundry.analysis
import mrfoundry.mesh
from mrfoundry.project import AnalysisWarning

if TYPE_CHECKING:
    from mrfoundry.app.field_panel import FieldPanel

_PACKAGES = (mrfoundry.mesh, mrfoundry.analysis)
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
    for package in _PACKAGES:
        for source in _package_sources(package):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            constants = _string_constants(tree)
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
        # A value is given so the cases that need one (spacing, wall counts) can match.
        warning = AnalysisWarning(
            code="out_of_range", message=_SENTINEL, quantity=quantity, value=1.0, valid_min=1.0
        )
        if panel.warning_message(warning) == _SENTINEL:
            without_message.append(quantity)
    assert not without_message, f"no message in FieldPanel.warning_message for {without_message}"


def test_a_coordinate_band_of_100_voxels_has_no_exponent() -> None:
    warning = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="coordinate_band_voxels",
        value=123.4,
        valid_max=0.01,
    )

    message = _panel().warning_message(warning)

    assert "e+" not in message.lower()
    assert "123 voxel" in message
    assert "0.01 voxel" in message


def test_an_unknown_quantity_keeps_the_english_message() -> None:
    warning = AnalysisWarning(code="x", message=_SENTINEL, quantity="not_a_quantity", value=1.0)

    assert _panel().warning_message(warning) == _SENTINEL
