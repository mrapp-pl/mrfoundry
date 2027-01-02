"""Every warning quantity that analysis and mesh code emits has a message in the panel.

The quantity names are read from the ``RuleWarning(quantity=...)`` calls in the source of
``mrfoundry.mesh``, ``mrfoundry.analysis`` and ``mrfoundry.workflow``. A new quantity
without a case in ``FieldPanel.warning_message`` would show only its English message in
every language, so this test fails until it is handled.
"""

import ast
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import mrfoundry.analysis
import mrfoundry.mesh
import mrfoundry.workflow
from mrfoundry.analysis.modulus import MODULUS_VOLUME_COUNTED_QUANTITIES
from mrfoundry.mesh.narrow_places import NarrowPlace, narrow_place_warning
from mrfoundry.mesh.near_bodies import NearBodies, near_bodies_warning
from mrfoundry.project import AnalysisWarning

if TYPE_CHECKING:
    from mrfoundry.app.field_panel import FieldPanel

_PACKAGES = (mrfoundry.mesh, mrfoundry.analysis, mrfoundry.workflow)
_SENTINEL = "ENGLISH MESSAGE OF THE ANALYSIS"

_CONVERSIONS = {("solidification_file.py", "_as_rule_warning")}
"""Module and function that turn a warning that already exists into a ``RuleWarning``.

Their quantity is a variable, because it is that of the warning they are given, and the scan
reads that name where the warning is built. ``_as_rule_warning`` puts the warnings of a
solidification run into the results file. For a warning of the import it makes the name
``import.<code>``. The app has no text for these names: it opens no results files."""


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


def _string_tables(tree: ast.Module) -> dict[str, set[str]]:
    """The values of the module-level dictionaries whose values are all plain strings."""
    tables: dict[str, set[str]] = {}
    for node in tree.body:
        if not (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)):
            continue
        if not (isinstance(node.value, ast.Dict) and node.value.values):
            continue
        values = [v.value if isinstance(v, ast.Constant) else None for v in node.value.values]
        texts = {value for value in values if isinstance(value, str)}
        if len(texts) == len(values):
            tables[node.target.id] = texts
    return tables


def _emitted_quantities() -> tuple[set[str], list[str]]:
    """Return the quantity names of all ``RuleWarning`` calls, and the calls it cannot read.

    Direct ``RuleWarning(quantity=...)`` calls are the only way these packages build a
    warning: ``test_the_scanned_packages_do_not_build_warnings_in_core`` asserts that none
    of them calls ``ValidityRange.check``, ``check_range`` or ``Constant.as_result``, which
    build warnings in ``mrfoundry.core``. If one starts to, extend this scan.
    """
    return _quantities_in(
        [
            (source, ast.parse(source.read_text(encoding="utf-8"), filename=str(source)))
            for package in _PACKAGES
            for source in _package_sources(package)
        ]
    )


def _quantities_in(trees: list[tuple[Path, ast.Module]]) -> tuple[set[str], list[str]]:
    names: set[str] = set()
    unresolved: list[str] = []
    # A quantity constant may be imported from another scanned module (the workflow reuses
    # the analysis quantities), so module constants are collected across all of them; a
    # name with two different values cannot be resolved this way.
    shared: dict[str, str | None] = {}
    for _source, tree in trees:
        for name, value in _string_constants(tree).items():
            shared[name] = value if shared.get(name, value) == value else None
    for source, tree in trees:
        local = _string_constants(tree)
        tables = _string_tables(tree)
        constants = {
            **{name: value for name, value in shared.items() if value is not None},
            **local,
        }
        converted = {
            node
            for function in tree.body
            if isinstance(function, ast.FunctionDef)
            and (source.name, function.name) in _CONVERSIONS
            for node in ast.walk(function)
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
            elif (
                isinstance(quantity, ast.Subscript)
                and isinstance(quantity.value, ast.Name)
                and quantity.value.id in tables
            ):
                # Which entry is not known here, so all of them count as emitted.
                names |= tables[quantity.value.id]
            elif node not in converted:
                unresolved.append(f"{source.name}:{node.lineno}")
    return names, unresolved


def _core_warning_calls(tree: ast.Module) -> list[int]:
    """Return the lines of calls that build a warning in ``mrfoundry.core``.

    ``check_range`` and ``as_result`` are recognised by name. ``ValidityRange.check`` is
    recognised by its signature, ``check(value, *, quantity=...)``: the keyword-only
    ``quantity`` is required, so a call without it cannot be one. This tells it from
    ``_FillSource.check(filled, thin_section_m)`` in ``mesh/generate.py``, which checks a
    mesh fill and has no ``quantity`` parameter.
    """
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if called in {"check_range", "as_result"} or (
            isinstance(func, ast.Attribute)
            and called == "check"
            and any(k.arg in {"quantity", None} for k in node.keywords)
        ):
            lines.append(node.lineno)
    return lines


def test_the_core_call_detector_tells_validity_checks_from_fill_checks() -> None:
    source = "\n".join(
        [
            "rng.check(1.0, quantity='x')",
            "check_range(1.0, rng, quantity='x')",
            "mod.check_range(1.0)",
            "constant.as_result()",
            "fill_source.check(filled, 0.5)",
        ]
    )
    assert _core_warning_calls(ast.parse(source)) == [1, 2, 3, 4]


def test_the_scanned_packages_do_not_build_warnings_in_core() -> None:
    """Turns the claim in ``_emitted_quantities`` into an assertion."""
    found = [
        f"{source.name}:{line}"
        for package in _PACKAGES
        for source in _package_sources(package)
        for line in _core_warning_calls(ast.parse(source.read_text(encoding="utf-8")))
    ]
    assert not found, f"warnings built in mrfoundry.core, not read by the scan: {found}"


def _panel() -> "FieldPanel":
    """A ``FieldPanel``; its tests are marked ``gui`` and use the shared ``qapp``."""
    from mrfoundry.app.field_panel import FieldPanel

    return FieldPanel()


def test_the_scan_reads_every_warning_quantity() -> None:
    names, unresolved = _emitted_quantities()

    # Fails when RuleWarning is built with a quantity that is not a plain string, a module
    # constant or an entry of a module table: extend the scan, or the test would silently
    # miss that warning.
    assert not unresolved, unresolved
    assert set(MODULUS_VOLUME_COUNTED_QUANTITIES.values()) <= names
    assert {"spacing_m", "inside_cells", "voxels_across_thinnest_wall"} <= names


def test_the_scan_leaves_out_only_the_named_conversions() -> None:
    call = "    return RuleWarning(quantity=quantity)"
    tree = ast.parse(
        "\n".join(
            [
                "def _as_rule_warning(quantity):",
                call,
                "def _another_function(quantity):",
                call,
                "RuleWarning(quantity=quantity)",
            ]
        )
    )

    _names, here = _quantities_in([(Path("solidification_file.py"), tree)])
    _names, elsewhere = _quantities_in([(Path("other.py"), tree)])

    assert sorted(here) == ["solidification_file.py:4", "solidification_file.py:5"]
    assert sorted(elsewhere) == ["other.py:2", "other.py:4", "other.py:5"]


def test_the_named_conversions_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    """An entry that is no longer needed must go."""
    modules = sorted(module for module, _function in _CONVERSIONS)
    monkeypatch.setitem(globals(), "_CONVERSIONS", set())

    _names, unresolved = _emitted_quantities()

    assert sorted(place.partition(":")[0] for place in unresolved) == modules


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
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


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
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


def _separate_riser_warnings(*names: str) -> list[AnalysisWarning]:
    """The warnings of the workflow for risers of two separate bodies with these names."""
    from mrfoundry.geometry import t0
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.workflow import BodyRole, MoldAssemblyBody
    from mrfoundry.workflow.distance_analysis import _rule_warning
    from mrfoundry.workflow.solidification import _separate_bodies_warnings

    boxes = [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((2.0, 0.0, 0.0), (3.0, 1.0, 1.0))]
    both = t0.boxes_union_mesh(boxes)
    mesh = SurfaceMesh.from_arrays(both.vertices, both.faces)
    bodies = [MoldAssemblyBody(name, BodyRole.RISER, mesh) for name in names]
    return [_rule_warning(warning) for warning in _separate_bodies_warnings(bodies)]


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_the_warning_about_separate_risers_names_the_riser_in_both_languages() -> None:
    from PySide6.QtCore import QCoreApplication, Qt, QTranslator

    from mrfoundry.app.languages import translation_binary

    panel = _panel()
    # Quotes, a backslash, braces, a line break and markup are part of a name.
    names = ["left", "right", "it's", 'a "b\'s" \\', "{count}", "x\ny", "<b>bold</b> holds 9"]
    warnings = _separate_riser_warnings(*names)
    assert len(warnings) == len(names)
    for name, warning in zip(names, warnings, strict=True):
        text = panel.warning_message(warning)
        assert text.startswith(f"The model of riser {name!r} holds 2 separate bodies. ")
    # The name is shown as it is, not read as markup.
    assert panel.warnings_label.textFormat() is Qt.TextFormat.PlainText

    unnamed = warnings[0].model_copy(update={"message": _SENTINEL})
    assert panel.warning_message(unnamed).startswith("The model of one riser holds 2 separate")
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        left, right = (panel.warning_message(warning) for warning in warnings[:2])
        assert left.startswith("Model nadlewu 'left' zawiera oddzielne bryły (2). ")
        assert right.startswith("Model nadlewu 'right' zawiera oddzielne bryły (2). ")
        assert panel.warning_message(unnamed).startswith("Model jednego nadlewu zawiera")
    finally:
        QCoreApplication.removeTranslator(translator)


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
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


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_a_coordinate_band_just_above_the_limit_differs_from_the_limit() -> None:
    warning = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="coordinate_band_voxels",
        value=0.0101,
        valid_max=0.01,
    )

    assert "is 0.0101 (more than 0.01)" in _panel().warning_message(warning)


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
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


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_a_narrow_place_is_shown_with_thickness_and_place() -> None:
    place = NarrowPlace(0.0122, (0.1, -0.075, 0.0061))
    warning = narrow_place_warning(place, 0.08, 0.02)
    fine = narrow_place_warning(place, 0.08, 0.002)

    def shown(message: str) -> str:
        return _panel().warning_message(
            AnalysisWarning(
                code=warning.code.value,
                message=message,
                quantity=warning.quantity,
                value=warning.value,
            )
        )

    assert "only about 12.2 mm thick at (100; -75; 6.1) mm" in shown(warning.message)
    assert "give its thickness" in shown(warning.message)
    assert "at (?) mm" in shown("another text")
    # Voxels small enough for the place: a thickness could only make the grid coarser.
    assert "only about 12.2 mm thick at (100; -75; 6.1) mm" in shown(fine.message)
    assert "nothing has to be done for the grid" in shown(fine.message)
    assert "give its thickness" not in shown(fine.message)


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_the_near_bodies_are_listed_with_gap_place_and_state() -> None:
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import translation_binary

    # Gaps of 0.5, 0.6, ... 1.4 mm, the first and every other one joined; voxels of 2 mm, so a
    # diagonal of 3.464 mm.
    pairs = tuple(
        NearBodies((0, i), i % 2, (0.0125, -0.03, 0.0), 0.0004 + 0.0001 * i) for i in range(1, 11)
    )

    def stored(some: tuple[NearBodies, ...]) -> AnalysisWarning:
        warning = near_bodies_warning(some, (0.002, 0.002, 0.002))
        assert warning is not None
        return AnalysisWarning(
            code=warning.code.value,
            message=warning.message,
            quantity=warning.quantity,
            value=warning.value,
        )

    panel = _panel()
    joined, apart = "count as one casting", "do not feed each other"
    two = panel.warning_message(stored(pairs[:2]))
    assert "(pairs of bodies: 2)" in two
    assert (
        "The gaps: 0.5 mm at (12.5; -30; 0) mm: bodies joined by the grid | "
        "0.6 mm at (12.5; -30; 0) mm: bodies kept apart." in two
    )
    assert joined in two
    assert apart in two
    assert "one voxel diagonal (3.464 mm)" in two
    assert apart not in panel.warning_message(stored(pairs[:1]))
    # Wider than the diagonal: the distances are right.
    wide = panel.warning_message(stored((NearBodies((0, 1), 0, (0.0, 0.0, 0.0), 0.0035),)))
    assert joined not in wide
    assert "too large" not in wide
    other = NearBodies((0, 1), 0, (0.0, 0.0, 0.0), 0.003, joined_through_others=True)
    through = panel.warning_message(stored((*pairs[:1], other)))
    assert "| 3 mm at (0; 0; 0) mm: bodies joined through another body." in through
    assert apart not in through
    unlisted = panel.warning_message(stored(pairs[:1]).model_copy(update={"message": _SENTINEL}))
    assert "between them (pairs of bodies: 1). If bodies belong together" in unlisted
    assert "If the gaps are meant" in unlisted
    assert "If the gaps are meant" in two
    # The grid keeps them apart already and the distances are right.
    assert "If the gaps are meant" not in wide
    # The narrowest gap is within the error of the facets of a STEP model.
    contact = near_bodies_warning(pairs[:2], (0.002, 0.002, 0.002), contact_gap_m=5.2e-4)
    assert contact is not None
    text = panel.warning_message(stored(pairs[:2]).model_copy(update={"message": contact.message}))
    assert "Where a gap is at most 0.52 mm wide, the error of the facets of this model" in text
    assert "counts as contact" not in two
    assert "takes it for contact" not in two
    # A warning stored by an earlier version, which named only bodies that the grid joins.
    earlier = AnalysisWarning(
        code="out_of_range",
        message=(
            "the voxel grid joins separate bodies of the casting model (1 pair): 0.5 mm apart, "
            "joined at (12.5, -30, 0) mm; the analyses take such bodies for one casting"
        ),
        quantity="joined_body_pairs",
        value=1.0,
    )
    old = panel.warning_message(earlier)
    assert "The gaps: 0.5 mm at (12.5; -30; 0) mm: bodies joined by the grid." in old
    assert joined in old
    assert "If the gaps are meant" in old
    ten = panel.warning_message(stored(pairs))
    assert "(pairs of bodies: 10)" in ten
    assert "The narrowest gaps: 0.5 mm at" in ten
    assert ten.count(" mm at (") == 8
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        panel.decimal_point = lambda: ","
        polish = panel.warning_message(stored(pairs[:2]))
    finally:
        QCoreApplication.removeTranslator(translator)
    assert polish == (
        "Oddzielne bryły modelu odlewu prawie się stykają, ale jest między nimi szczelina (par "
        "brył: 2). Szczeliny: 0,5 mm w punkcie (12,5; -30; 0) mm: bryły połączone przez siatkę | "
        "0,6 mm w punkcie (12,5; -30; 0) mm: bryły rozdzielone. Bryły połączone przez siatkę są "
        "traktowane jak jeden odlew: przewężenie lub droga zasilania między nimi może przebiegać "
        "przez formę, a wyznaczenie najcieńszej ścianki może być niemożliwe. Bryły rozdzielone nie "
        "zasilają się nawzajem. Gdy dwie bryły leżą naprzeciw siebie w odległości mniejszej "
        "niż jedna przekątna woksela (3,464 mm), odległości w całym odlewie mogą być za duże "
        "nawet o mniej więcej tę wartość, a "
        "obok szczeliny jeszcze bardziej. Jeśli bryły stanowią całość, na przykład nadlew i "
        "odlew, zlikwiduj szczelinę i połącz je w programie CAD. Jeśli szczeliny są zamierzone, "
        "podaj rozmiar woksela mniejszy niż najwęższa z nich: siatka rozdzieli wtedy bryły."
    )


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_a_body_gap_of_an_earlier_version_is_still_called_a_gap() -> None:
    from mrfoundry.analysis.distance_analysis import BODY_GAP_QUANTITY, _body_gap_warning

    new = AnalysisWarning(
        code="out_of_range",
        message=_body_gap_warning(0.004).message,
        quantity=BODY_GAP_QUANTITY,
        valid_min=0.004,
    )
    old = new.model_copy(
        update={
            "message": "separate bodies of the model lie less than one voxel diagonal (4 mm) apart"
        }
    )
    assert _panel().warning_message(new).startswith("Bodies of the model that touch or overlap")
    assert _panel().warning_message(old).startswith("Separate bodies of the model lie less than")


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_an_unknown_quantity_keeps_the_english_message() -> None:
    warning = AnalysisWarning(code="x", message=_SENTINEL, quantity="not_a_quantity", value=1.0)

    assert _panel().warning_message(warning) == _SENTINEL


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_the_model_extent_warnings_show_the_wall_the_extent_and_the_count() -> None:
    # Issue #327: a 400 mm wall given for a 40 mm thick block.
    panel = _panel()
    above = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="given_thinnest_wall_m",
        value=0.4,
        valid_min=0.0,
        valid_max=0.04,
        unit="m",
    )
    assert "400 mm is thicker than the model (40 mm" in panel.warning_message(above)
    few = AnalysisWarning(
        code="out_of_range",
        message=_SENTINEL,
        quantity="voxels_across_smallest_extent",
        value=0.5,
        valid_min=4.0,
        unit="1",
    )
    message = panel.warning_message(few)
    assert "Only 0.50 voxels across the smallest dimension of the model" in message
    assert "at least 4 are needed" in message


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_the_head_error_of_the_fill_profile_can_have_either_sign() -> None:
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import ensure_translation_binary

    warning = AnalysisWarning(
        code="low_confidence",
        message=_SENTINEL,
        quantity="effective_head_error_bound",
        value=0.048,
        valid_min=0.0,
        valid_max=0.01,
    )
    panel = _panel()

    assert panel.warning_message(warning).endswith(
        "can be too high or too low by up to 4.8 %, and the choke too small or too large."
    )
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        panel.decimal_point = lambda: ","
        polish = panel.warning_message(warning)
    finally:
        QCoreApplication.removeTranslator(translator)
    assert polish != panel.warning_message(warning)
    assert "4,8 %" in polish
    assert "{" not in polish


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_an_unknown_orientation_asks_for_a_repair_and_not_for_a_finer_spacing() -> None:
    message = _panel().warning_message(_warning("surface_orientation"))
    assert "was not checked against the model" in message
    assert "Where bodies overlap, the voxel grid is empty, whatever its spacing" in message
    assert "Repair the orientation in CAD" in message

    unresolved = AnalysisWarning(
        code="out_of_range", message="x", quantity="unresolved_surface_fraction", value=0.1
    )
    message = _panel().warning_message(unresolved)
    assert "a finer voxel spacing does not fill the overlap of bodies" in message


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("quantity", ["zone_block_modulus", "zone_block_zones"])
@pytest.mark.parametrize(
    ("language", "text"),
    [
        ("en", "does not change the total volume of the zones they join."),
        ("pl", "nie zmienia łącznej objętości stref, które te części łączą."),
    ],
)
def test_the_thick_part_texts_say_that_the_grid_divides_the_volume(
    quantity: str, language: str, text: str
) -> None:
    """Issue #2518: equal bosses on a common wall can get very different volumes."""
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    if language == "pl":
        assert translator.load(str(translation_binary("pl")))
        assert QCoreApplication.installTranslator(translator)
    try:
        assert text in _panel().warning_message(_warning(quantity))
    finally:
        QCoreApplication.removeTranslator(translator)


# What a text says when it advises a finer voxel spacing.
_FINER_ADVICE = {
    "en": ("ive a finer voxel spacing", "with a finer voxel spacing", "or a finer", "give a voxel"),
    "pl": ("mniejszy rozmiar woksela", "mniejszym rozmiar", "rozmiar woksela mniejszy"),
}
# The only sentence that names a finer spacing without advising it.
_DENIALS = {"en": "does not fill the overlap of bodies", "pl": "nie wypełni części wspólnej brył"}
# What stays of a last sentence that says more than the advice.
_KEPT_FACTS = {
    "en": {
        "unresolved_surface_fraction": "Walls thinner than a voxel can be missing",
        "voxels_across_smallest_extent": "A given thinnest wall must not be thicker than the model",
    },
    "pl": {
        "unresolved_surface_fraction": "Może brakować ścianek cieńszych niż woksel",
        "voxels_across_smallest_extent": "Podana najcieńsza ścianka nie może być grubsza niż model",
    },
}
_NO_FINER = {
    "en": "The cell limit does not allow a finer voxel spacing.",
    "pl": "Limit liczby komórek nie pozwala na mniejszy rozmiar woksela.",
}


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_text_advises_a_finer_spacing_at_the_cell_limit(
    language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2681: the cell limit set the spacing, so a finer one cannot be given."""
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app import field_panel
    from mrfoundry.app.languages import translation_binary

    panel = _panel()
    names, _unresolved = _emitted_quantities()
    # The comparison of two grids does not run at the limit: h/2 would exceed it.
    names -= {name for name in names if "convergence" in name or "offset" in name}
    # That of the grid of casting and mold, which has a limit of its own.
    names.discard("contact_area_ratio")
    translator = QTranslator()
    if language == "pl":
        assert translator.load(str(translation_binary("pl")))
        assert QCoreApplication.installTranslator(translator)
    try:
        usual = {name: panel.warning_message(_warning(name)) for name in names}
        monkeypatch.setattr(field_panel.FieldPanel, "_at_cell_limit", lambda _self: True)
        limited = {name: panel.warning_message(_warning(name)) for name in names}
    finally:
        QCoreApplication.removeTranslator(translator)
    changed = {name for name in names if limited[name] != usual[name]}
    spacing_advice = {"en": "or the voxel spacing explicitly", "pl": "albo rozmiar woksela"}
    assert spacing_advice[language] in usual["thinnest_wall_estimate_change_voxels"]
    assert not any(spacing_advice[language] in text for text in limited.values())
    assert changed >= field_panel._FINER_SPACING_QUANTITIES
    for name in field_panel._FINER_SPACING_QUANTITIES:
        first, _, last = usual[name].rpartition(". ")
        if name in _KEPT_FACTS[language]:
            first += f". {_KEPT_FACTS[language][name]}"
        assert limited[name] == f"{first}. {_NO_FINER[language]}"
        assert any(advice in last for advice in _FINER_ADVICE[language]), (name, last)
    # An earlier sentence may say what a finer spacing does not do, and is not advice.
    advising = {
        name
        for name, text in limited.items()
        for sentence in text.split(". ")
        if sentence != _NO_FINER[language]
        and any(advice in sentence for advice in _FINER_ADVICE[language])
        and _DENIALS[language] not in sentence
    }
    assert not advising, [limited[name] for name in sorted(advising)]


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
def test_the_window_says_that_the_memory_was_too_small_for_the_finer_grid() -> None:
    from mrfoundry.workflow.distance_analysis import FINER_GRID_MEMORY_QUANTITY

    text = _panel().warning_message(
        AnalysisWarning(
            code="low_confidence", message="stored", quantity=FINER_GRID_MEMORY_QUANTITY, value=1e6
        )
    )
    assert text.startswith("There was not enough memory for the finer grid")
