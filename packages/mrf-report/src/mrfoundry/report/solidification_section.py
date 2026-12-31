"""Report section that shows one solidification run with its inputs and its limits (ADR 0014).

The section is an HTML fragment rendered from objects that already exist in ``mrf-workflow``: the
:class:`~mrfoundry.workflow.solidification.SolidificationInputs` and the
:class:`~mrfoundry.workflow.solidification.SolidificationRun` made with them. It is not part of the
project report: a project does not store a solidification run.

Every number comes from the inputs, the run or its provenance; only the volume of the model comes
from the caller. The last place to freeze is looked up in the solidification times, and its position
is the center that the grid gives for that voxel. Three things are derived for display: the size of
the box around the voxels of the casting, that of the model of another body, and the difference of
the volume on the grid from that of the model. The rest is the display conversion, with the exact SI
value next to it: lengths in mm, volumes in cm3, temperatures in degC, and a time from one minute on
also in minutes. The temperatures in the tables of a material stay in K. Inputs without a conversion
are shown exactly, results are rounded to six significant digits.

A value without a source reads ``TODO(source)``, and one that is not known is named as not known.
The properties that the solver calculates with or only checks are those of :func:`_use`; a test
compares them with the source keys that the solver returns. Every text from the inputs, the warnings
and the sources goes through :func:`~mrfoundry.report.html.escape_bidi_closed`.

Importing this module loads the solver, so the package does not import it (#2690).
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from mrfoundry.core.constants import is_placeholder_key
from mrfoundry.core.units import display_zero, format_significant, k_to_degc, s_to_min
from mrfoundry.report.digits import format_with_uncertainty_mm
from mrfoundry.report.gating_section import (
    _DASH,
    _NO_RANGE,
    _NO_SOURCE,
    _NOT_APPLICABLE,
    _NOT_GIVEN,
    _columns,
    _header_table,
    _keys,
    _length,
    _listed,
    _number,
    _positions,
    _rounded,
)
from mrfoundry.report.html import (
    _FOR_PRINT,
    _exact,
    _mm,
    _scaled,
    _table,
    _volume,
    _warnings_block,
)
from mrfoundry.report.html import escape_bidi_closed as _e
from mrfoundry.report.solidification_words import (
    BODY_ROLE_WORDS,
    MATERIAL_LAYER_WORDS,
    MATERIALS_FROM_WORDS,
    PROPERTY_WORDS,
    SIDE_WORDS,
    SPACING_SOURCE_WORDS,
    TEMPERATURE_ORIGIN_WORDS,
)
from mrfoundry.workflow.solidification import (
    CASTING_BODY_NAME,
    RISER_COMPARISON_LIMITS,
    SEPARATE_CASTINGS_QUANTITY,
    BodyTimes,
    SolidificationInputs,
    SolidificationRun,
    compare_risers_with_casting,
)

__all__ = ["render_solidification_section"]

_GIVEN: Final = "given for this run"
_NOT_SOLID: Final = "<strong>not known: not all of it was solid at the end of the run</strong>"
_NO_VOXEL: Final = "<strong>not known: the body has no voxel</strong>"

_ONLY_CHECKED: Final = " (only checked)"

_MINUTES_FROM_S: Final = 60.0
"""A shorter time is shown in seconds alone."""

_ROUNDING_RTOL: Final = 1e-9
"""Relative difference of two numbers that is only rounding. A numerical parameter."""

_NBSP: Final = "\N{NO-BREAK SPACE}"

_AXES: Final = ("x", "y", "z")

_LEFT_OUT: Final = (
    "Of a thermocouple, the sheet has the highest temperature and the one at the end of the run, "
    "not the curve. The temperature fields and the time of every voxel are not on this sheet.",
    "The last place to freeze is one voxel. Other places can freeze at the same or nearly the same "
    "time, and the sheet does not name them.",
    "The time of a body is that of its last voxel. The result names a riser that was solid before "
    "the casting; that a riser is not named does not show that it feeds the casting.",
    "What was followed during the run, such as pockets cut off from every riser or the Niyama "
    "criterion, is not on this sheet; only its warnings are.",
)
"""What the sheet itself leaves out, after the assumptions of the solver."""

_InputRow = tuple[str, str, str]
"""Label (plain text), value and source (HTML)."""


def render_solidification_section(
    inputs: SolidificationInputs,
    run: SolidificationRun,
    *,
    model_volume_m3: float | None = None,
) -> str:
    """Return the HTML fragment that shows a solidification run.

    The section has the result with the number of warnings, the warnings in full, the inputs with
    their sources, the values of the materials with their sources, the grid, the time step, the
    limits of the model and the source keys of the run. The result comes first, because the warnings
    of a run with many bodies can fill pages.

    The same arguments give the same text: no time, no file and no random number goes into it.

    Args:
        inputs: The inputs the run was made with.
        run: What :func:`~mrfoundry.workflow.solidification.run_solidification` returned for
            ``inputs``. All of ``run.warnings`` are shown. A run does not know the warnings of
            reading the models of the other bodies, so the caller puts them there, as
            ``mrf solidify`` does.
        model_volume_m3: The volume of the casting model,
            :attr:`~mrfoundry.workflow.solidification.PreparedSolidification.model_volume_m3`. A
            run does not record it. Without it, or when it is not positive, the section says that
            it is not known.

    Raises:
        ValueError: The run was not made with ``inputs``: its record has another value for one of
            them. The surfaces of the bodies and the values of the materials are not compared; the
            section shows those of the record, and the sizes of the models of the other bodies are
            those of ``inputs``. So not every mix-up is found: the caller must pass
            the inputs of the run.
    """
    _check_same_run(inputs, run)
    parts = [
        "<section>",
        "<h2>Solidification simulation</h2>",
        "<p><strong>The results of this simulation have not been compared with measured castings."
        "</strong> It is a simulation of the heat flow in the casting and the mold. Its limits are "
        "listed below.</p>",
        "<h3>Result</h3>",
        _warning_count(run),
        _result_table(inputs, run),
        _early_risers(run),
        _warnings_block(run.warnings) if run.warnings else "",
        "<h3>Metal bodies</h3>",
        _bodies_table(run),
        "<h3>Casting on the voxel grid</h3>",
        _casting_table(run, model_volume_m3),
        "<h3>Inputs</h3>",
        _inputs_table(inputs, run),
        "<h3>Bodies in the mold</h3>",
        _given_bodies_table(inputs, run),
        "<h3>Conditions on the outer sides</h3>",
        _outer_table(run),
        "<h3>Thermocouples</h3>",
        _thermocouples(run),
        "<h3>Material values</h3>",
        _materials(run),
        "<h3>Voxel grid</h3>",
        _grid_table(run),
        "<h3>Time step</h3>",
        _time_step_table(run),
        "<h3>Limits of the model</h3>",
        _bullets((*run.result.assumptions, *_LEFT_OUT)),
        "<h3>Source keys of the run</h3>",
        '<p class="note">Those of the two temperatures and of the materials. The source of a '
        "condition on an outer side is in the table of the conditions.</p>",
        f"<p>{_keys(run.source_keys)}</p>",
        "</section>",
    ]
    return "\n".join(parts)


def _check_same_run(inputs: SolidificationInputs, run: SolidificationRun) -> None:
    """Raise when the record of the run has another value for an input."""
    used = run.provenance["inputs"]
    solver = run.result.provenance
    settings = inputs.settings
    bodies = used["bodies"][1:]  # the workflow puts the casting first
    alloy_id = used["alloy_id"]
    open_tops = [body.name for body in inputs.bodies if body.open_top]
    if inputs.open_casting_top:
        open_tops.insert(0, used["bodies"][0]["name"])
    pairs: list[tuple[str, object, object]] = [
        ("alloy_id", inputs.alloy_id or alloy_id, alloy_id),
        ("sand_material", inputs.sand_material, used["sand_material"]),
        ("sand_thickness_m", _plain(inputs.sand_thickness_m), used["sand_thickness_m"]),
        ("materials", inputs.materials is not None, used["materials_from"] == "caller"),
        ("mold_type", inputs.mold_type, used["mold_type"]),
        ("spacing_m", inputs.spacing_m, used["spacing_m"]),
        ("thinnest_wall_m", inputs.thinnest_wall_m, used["thinnest_wall_m"]),
        ("metal_contents", inputs.metal_contents, used["metal_contents"]),
        ("mold_above_open_top_m", inputs.mold_above_open_top_m, used["mold_above_open_top_m"]),
        ("open_top", open_tops, used["open_tops"]),
        (
            "bodies",
            [(body.name, body.role.value, body.material or alloy_id) for body in inputs.bodies],
            [(body["name"], body["role"], body["material"]) for body in bodies],
        ),
        (
            "thermocouples",
            [(point.name, list(point.position_m)) for point in inputs.thermocouples],
            [(point["name"], point["position_m"]) for point in used["thermocouples"]],
        ),
        (
            "outer",
            {"sides": {}, "open_metal": None}
            if inputs.outer is None
            else inputs.outer.to_provenance(),
            solver["outer"],
        ),
        *(
            (f"settings.{name}", _plain(getattr(settings, name)), solver["settings"][name])
            for name in ("end_time_s", "output_times_s", "stop_when_solid")
        ),
    ]
    for name, given in (
        ("pour_temperature", inputs.pour_temperature_k),
        ("mold_temperature", inputs.mold_temperature_k),
    ):
        pairs.append((f"{name}_k", given is not None, used[name]["origin"] == "caller"))
        if given is not None:
            pairs.append((f"{name}_k", float(given.value), used[name]["value_k"]))
            keys = [key for key in given.source_keys if not is_placeholder_key(key)]
            pairs.append((f"{name}_k", list(dict.fromkeys(keys)), used[name]["source_keys"]))
    if inputs.up is not None and used["up"] is not None:
        pairs.append(("up", True, _same_direction(_plain(inputs.up), used["up"])))
    # The end time shortens a longer step, and then the factor is not the one asked for.
    step = run.result.time_step
    if settings.time_step_s is not None:
        asked_s = min(settings.time_step_s, settings.end_time_s)
        pairs.append(("settings.time_step_s", asked_s, step.time_step_s))
    elif settings.safety_factor is not None and step.time_step_s < settings.end_time_s:
        same = math.isclose(settings.safety_factor, step.safety_factor, rel_tol=_ROUNDING_RTOL)
        pairs.append(("settings.safety_factor", True, same))
    for name, value, recorded in pairs:
        if value != recorded:
            raise ValueError(f"the run was not made with these inputs: {name} differs")


def _same_direction(given: Sequence[float], unit_vector: Sequence[float]) -> bool:
    length = math.hypot(*given)
    return all(
        math.isclose(a / length, b, rel_tol=_ROUNDING_RTOL, abs_tol=_ROUNDING_RTOL)
        for a, b in zip(given, unit_vector, strict=True)
    )


def _plain(value: Any) -> Any:
    """An array, or a sequence of numbers, as the lists of the provenance."""
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [_plain(item) for item in value]
    return value


# --- result -----------------------------------------------------------------------------


def _warning_count(run: SolidificationRun) -> str:
    """How many warnings follow the result, or that there are none."""
    count = len(run.warnings)
    if not count:
        return _warnings_block(())
    what = "1 warning" if count == 1 else f"{count} warnings"
    return (
        f"<p><strong>This run has {what}.</strong> Read the result with "
        f"{'it: it is' if count == 1 else 'them: they are'} in full after the result, under "
        f'"Warnings ({count})".</p>'
    )


def _result_table(inputs: SolidificationInputs, run: SolidificationRun) -> str:
    result = run.result
    times_s = [region.last_solidification_time_s for region in run.regions]
    known_s = [time_s for time_s in times_s if time_s is not None]
    last_s = max(known_s) if known_s and len(known_s) == len(times_s) else None
    return _table(
        [
            (
                "All metal solid at the end of the run",
                "<strong>no: the run ended before all metal was solid</strong>"
                if last_s is None
                else "yes",
            ),
            (
                "Stopped before its end time by the user",
                "<strong>yes</strong>" if result.stopped_by_caller else "no",
            ),
            ("Simulated time", _time(result.end_time_s)),
            ("End time asked for", _time(inputs.settings.end_time_s)),
            ("Last metal solid after", _NOT_SOLID if last_s is None else _time(last_s)),
            ("Last place to freeze", _NOT_SOLID if last_s is None else _last_place(run, last_s)),
            ("Voxels that were solid and melted again", _exact(result.remelted_cells)),
        ]
    )


def _early_risers(run: SolidificationRun) -> str:
    """The risers that were solid before the casting, in the words of ``mrf solidify``."""
    separate = any(warning.quantity == SEPARATE_CASTINGS_QUANTITY for warning in run.warnings)
    lines = [
        comparison.describe_early(separate_castings=separate)
        for comparison in compare_risers_with_casting(run.bodies, run.result.end_time_s)
    ]
    early = [line for line in lines if line is not None]
    if not early:
        return ""
    return (
        "<p><strong>Solid before the casting:</strong></p>"
        f'{_bullets(early)}<p class="note">{_e(RISER_COMPARISON_LIMITS)}</p>'
    )


def _last_place(run: SolidificationRun, last_s: float) -> str:
    """The first voxel with the latest solidification time, and the body it belongs to."""
    grid, generated = run.result.domain, run.domain
    cell = [int(index[0]) for index in (run.result.solidification_time_s == last_s).nonzero()]
    point = ", ".join(
        f"{name} {_position(float(grid.centers_m(axis)[cell[axis]]), grid.spacing_m[axis])}"
        for axis, name in enumerate(_AXES)
    )
    number = 1
    if generated.body_ids is not None:
        low = generated.body_ids_low
        number = int(generated.body_ids[tuple(i - j for i, j in zip(cell, low, strict=True))])
    return (
        f"{point}: the center of a voxel of the body {_e(generated.metal_bodies[number - 1])}, "
        "in model coordinates"
    )


def _bodies_table(run: SolidificationRun) -> str:
    table = _columns(
        (
            "Body",
            "Kind",
            "Volume that the run counts",
            "Last voxel solid after",
            "Volume not solid",
        ),
        (
            (
                _e(body.name),
                _e(BODY_ROLE_WORDS[body.category.value]),
                _volume(body.volume_m3),
                _body_time(body),
                _volume(body.unfinished_volume_m3),
            )
            for body in run.bodies
        ),
        print_split=3,
    )
    if _is_cut(run):
        table += (
            '<p class="note">A side of the model is a plane of symmetry: the volumes are those of '
            "the part that was simulated, not of the whole casting.</p>"
        )
    if all(region.last_solidification_time_s is not None for region in run.regions):
        return table
    return (
        f'{table}<p class="note">The run ended before all metal was solid, so a body that was '
        "solid can still melt again later: its time may not be the last one.</p>"
    )


def _is_cut(run: SolidificationRun) -> bool:
    sides = run.result.provenance["outer"]["sides"].values()
    return any(side["kind"] == "symmetry_plane" for side in sides)


def _casting_table(run: SolidificationRun, model_volume_m3: float | None) -> str:
    """The size and the volume of the voxels of the casting, next to the volume of its model, and
    the volume that the run counts when it is another one."""
    (casting,) = (body for body in run.bodies if body.name == CASTING_BODY_NAME)
    (on_grid,) = (body for body in run.domain.bodies if body.name == CASTING_BODY_NAME)
    volume_m3 = on_grid.cell_count * run.result.domain.cell_volume_m3
    if model_volume_m3 is None:
        model = difference = "<strong>not known</strong>"
    elif not model_volume_m3 > 0.0:  # such as that of a surface with its inside out
        model = "<strong>not known: the surface of the model gives no positive volume</strong>"
        difference = "<strong>not known</strong>"
    else:
        model = _volume(model_volume_m3)
        difference = _difference((volume_m3 - model_volume_m3) / model_volume_m3)
    table = _table(
        [
            ("Size of its voxels", _size(_voxels_size_m(run, casting))),
            ("Volume of its voxels", _volume(volume_m3)),
            ("Volume of the model", model),
            ("Difference from the volume of the model", difference),
            *(
                []
                if run.domain.metal_contents is None
                else [("Volume that the run counts", _volume(casting.volume_m3))]
            ),
        ]
    )
    if _is_cut(run):
        table += (
            '<p class="note">A side of the model is a plane of symmetry: the size and the volumes '
            "are those of the part that was simulated, not of the whole casting.</p>"
        )
    return table


def _voxels_size_m(run: SolidificationRun, casting: BodyTimes) -> list[float]:
    """The box around the voxels of the casting, as ``casting_size_m`` of ``mrf-app`` gives it.

    The input file and the window allow no other body of this category.
    """
    grid = run.result.domain
    voxels = grid.mask_of(casting.category)
    sizes_m = []
    for axis, spacing_m in enumerate(grid.spacing_m):
        others = tuple(other for other in range(3) if other != axis)
        (layers,) = voxels.any(axis=others).nonzero()
        sizes_m.append(float((layers[-1] - layers[0] + 1) * spacing_m) if layers.size else 0.0)
    return sizes_m


def _difference(fraction: float) -> str:
    """A relative difference in percent with its sign and one decimal, as ``mrf solidify`` has it.

    Adding 0.0 turns a rounded -0.0 into 0.0.
    """
    return _exact(fraction, shown=f"{round(100.0 * fraction, 1) + 0.0:+.1f} %")


def _body_time(body: BodyTimes) -> str:
    if body.last_solidification_time_s is not None:
        return _time(body.last_solidification_time_s)
    return _NOT_SOLID if body.volume_m3 > 0.0 else _NO_VOXEL


# --- inputs -----------------------------------------------------------------------------


def _inputs_table(inputs: SolidificationInputs, run: SolidificationRun) -> str:
    used = run.provenance["inputs"]
    settings = inputs.settings
    open_tops = used["open_tops"]
    wall_m, spacing_m = used["thinnest_wall_m"], used["spacing_m"]
    rows: list[_InputRow] = [
        (
            "Alloy",
            _e(used["alloy_id"]),
            "from the project" if inputs.alloy_id is None else _GIVEN,
        ),
        ("Molding sand", _e(used["sand_material"]), _GIVEN),
        _temperature_row("Pouring temperature", used["pour_temperature"]),
        _temperature_row("Mold temperature before pouring", used["mold_temperature"]),
        ("Sand thickness asked for", _sides(run.domain.sand_thickness_m, _length), _GIVEN),
        (
            "Mold height above the highest open top",
            *_up_to_open_top(open_tops, used["mold_above_open_top_m"]),
        ),
        (
            "Upward direction",
            *(
                ("not used: no open top", _DASH)
                if used["up"] is None
                else (
                    f"({', '.join(_number(part) for part in used['up'])}) in model coordinates",
                    "from the project" if inputs.up is None else _GIVEN,
                )
            ),
        ),
        ("Materials from", _materials_from(run), _DASH),
        _optional("Mold type", used["mold_type"], _e, _NOT_GIVEN),
        _optional("Voxel size asked for", spacing_m, _length, "not given: chosen by the program"),
        _optional("Thinnest wall given", wall_m, _length, "not given: estimated by the program"),
        (
            "Metal in the voxels at the surface asked for",
            "the true amount" if used["metal_contents"] else "every metal voxel counts as full",
            _GIVEN,
        ),
        ("End time", _time(settings.end_time_s), _GIVEN),
        ("Stop when all metal is solid", "yes" if settings.stop_when_solid else "no", _GIVEN),
        _optional(
            "Output times",
            settings.output_times_s or None,
            lambda times: _output_times(times, run.result.end_time_s),
            "not given: only the end of the run",
        ),
        _optional("Time step asked for", settings.time_step_s, _seconds, "not given"),
        _optional(
            "Safety factor of the time step",
            settings.safety_factor,
            _number,
            "not used: the time step was given"
            if settings.time_step_s is not None
            else "not given: the default of the program, see the time step below",
        ),
    ]
    return _header_table(("Input", "Value", "Source"), ((_e(row[0]), *row[1:]) for row in rows))


def _output_times(times_s: Sequence[float], end_s: float) -> str:
    """The times in seconds alone, because a list with minutes would read as more times."""
    later = " (those after the end of the run were not reached)" if times_s[-1] > end_s else ""
    return f"{', '.join(_output_time(float(at)) for at in times_s)}{later}"


def _output_time(time_s: float) -> str:
    """A time of the list, which is running text for print too: there can be many of them.

    For print, the exact value follows only when it is another number than the one shown, and no
    line ends between a number and its unit.
    """
    if not _FOR_PRINT.get():
        return _seconds(time_s)
    shown = format_significant(display_zero(time_s))
    exact = "" if float(shown) == time_s else f" ({time_s!r}{_NBSP}s)"
    return f"{shown}{_NBSP}s{exact}"


def _optional(label: str, value: Any, show: Any, otherwise: str) -> _InputRow:
    """A row of an input that may be left out (``value`` is then ``None``)."""
    return (label, otherwise, _DASH) if value is None else (label, show(value), _GIVEN)


def _up_to_open_top(open_tops: Sequence[str], height_m: float | None) -> tuple[str, str]:
    if not open_tops:
        return "not used: no open top", _DASH
    if height_m is None:
        return "not given: the sand thickness was used", _DASH
    return _length(height_m), _GIVEN


def _temperature_row(label: str, used: Mapping[str, Any]) -> _InputRow:
    origin = TEMPERATURE_ORIGIN_WORDS[used["origin"]]
    return label, _temperature(used["value_k"]), f"{_keys(used['source_keys'])} ({_e(origin)})"


def _materials_from(run: SolidificationRun) -> str:
    words = _e(MATERIALS_FROM_WORDS[run.provenance["inputs"]["materials_from"]])
    profile = run.provenance["profile"]
    if profile is None:
        return f"{words}; no foundry profile was used"
    draft = ", <strong>a draft</strong>" if profile["draft"] else ""
    return (
        f"{words}; foundry profile <code>{_e(profile['id'])}</code> "
        f"revision {_e(profile['revision'])}{draft}"
    )


def _sides(pairs: Iterable[Iterable[Any]], show: Any) -> str:
    """One value for each side of the box, in the order of the axes."""
    values = [show(value) for pair in pairs for value in pair]
    return _listed(
        f"{_e(name)}: {value}" for name, value in zip(SIDE_WORDS.values(), values, strict=False)
    )


def _given_bodies_table(inputs: SolidificationInputs, run: SolidificationRun) -> str:
    used = run.provenance["inputs"]
    # The inputs have no model of the casting, and _check_same_run has compared the others.
    sizes = [
        "see the casting on the voxel grid",
        *(_size(body.surface_mesh.extent_m.tolist()) for body in inputs.bodies),
    ]
    table = _columns(
        ("Body", "Kind", "Material", "Open top", "Size of the model", "Surface SHA-256"),
        (
            (
                _e(body["name"]),
                _e(BODY_ROLE_WORDS[body["role"]]),
                _e(body["material"]),
                "yes" if body["name"] in used["open_tops"] else "no",
                size,
                f"<code>{_e(body['surface_sha256'])}</code>",
            )
            for body, size in zip(used["bodies"], sizes, strict=True)
        ),
        print_split=4,
    )
    note = "The surface SHA-256 is that of the vertices and triangles in meters, not of a file."
    if len(used["bodies"]) > 1:
        note += " The model files of the bodies besides the casting are not known: a run does not "
        note += "record them."
    return f'{table}<p class="note">{note}</p>'


def _outer_table(run: SolidificationRun) -> str:
    """The conditions, those that were not given included."""
    outer = run.result.provenance["outer"]
    has_open_top = bool(run.provenance["inputs"]["open_tops"])
    default = ("not given: no heat passes", "the default of the program")
    rows = [
        (_e(words), *(_condition(outer["sides"][side]) if side in outer["sides"] else default))
        for side, words in SIDE_WORDS.items()
        if side in outer["sides"] or side != "outside" or has_open_top
    ]
    open_metal = outer["open_metal"]
    rows.append(
        (
            "open metal surfaces",
            *((_NOT_GIVEN, _DASH) if open_metal is None else _condition(open_metal)),
        )
    )
    return _header_table(("Side", "Condition", "Source"), rows)


def _condition(given: Mapping[str, Any]) -> tuple[str, str]:
    """The condition and its source. Only a heat transfer coefficient has a source of its own."""
    kind = given["kind"]
    if kind == "adiabatic":
        return "no heat passes", _GIVEN
    if kind == "symmetry_plane":
        return "plane of symmetry", _GIVEN
    if kind == "prescribed_temperature":
        return f"held at {_temperature(given['temperature_k'])}", _GIVEN
    coefficient = _number(given["heat_transfer_coefficient_w_per_m2_k"], "W/(m2*K)")
    source = given["source"]
    return (
        f"heat transfer coefficient {coefficient} to an environment at "
        f"{_temperature(given['environment_temperature_k'])}",
        f"coefficient: {_NO_SOURCE if is_placeholder_key(source) else _e(source)}; "
        f"temperature: {_GIVEN}",
    )


def _thermocouples(run: SolidificationRun) -> str:
    points = run.result.thermocouples
    if not points:
        return "<p>No thermocouple was given.</p>"
    return _columns(
        (
            "Thermocouple",
            "Position",
            "Material there",
            "Temperature read",
            "Highest temperature",
            "Temperature at the end of the run",
        ),
        (
            (
                _e(point.name),
                _listed(
                    f"{name} {_position(value, spacing_m)}"
                    for name, value, spacing_m in zip(
                        _AXES, point.position_m, run.result.domain.spacing_m, strict=True
                    )
                ),
                _e(point.material),
                "between voxel centers"
                if point.interpolated
                else "from whole voxels, because another material is near",
                _temperature(float(point.temperature_k.max())),
                _temperature(float(point.temperature_k[-1])),
            )
            for point in points
        ),
        print_split=4,
    )


# --- materials --------------------------------------------------------------------------


def _materials(run: SolidificationRun) -> str:
    """The values of every material of the run, from the record of the solver."""
    note = (
        '<p class="note">These are the materials that the run used, with the values it calculated '
        "with. A value marked as only checked does not change the calculated times. A table over "
        "temperature is interpolated between its points and never extrapolated.</p>"
    )
    sands = {
        entry.material for entry in run.result.domain.table.entries if entry.category == "sand"
    }
    return note + "".join(
        _material(given, is_sand=given["id"] in sands)
        for given in run.result.provenance["materials"]
    )


def _use(prop: str, material: Mapping[str, Any], *, is_sand: bool) -> str | None:
    """How the solver uses this property: ``""`` when it calculates with it, a remark for the label
    when it only checks it, ``None`` when it does not read it.

    The liquid density only converts a solid fraction by volume. The liquidus and the solidus set
    the solidification times of an alloy described by its enthalpy; for any other alloy they are
    only compared with the temperatures at which it freezes. The moisture of a sand only decides
    about a warning.
    """
    if prop == "density_liquid_kg_per_m3":
        by_volume = any(entry.get("basis") == "volume" for entry in material["entries"])
        return "" if by_volume else None
    if prop in ("liquidus_temperature_k", "solidus_temperature_k"):
        return "" if material.get("thermal_model") == "enthalpy" else _ONLY_CHECKED
    if prop == "moisture_mass_fraction":
        return _ONLY_CHECKED if is_sand else None
    return "" if prop in PROPERTY_WORDS else None


def _material(material: Mapping[str, Any], *, is_sand: bool) -> str:
    order = list(PROPERTY_WORDS)
    uses = [
        (entry, _use(entry["property"], material, is_sand=is_sand)) for entry in material["entries"]
    ]
    others = [entry for entry, use in uses if use is None]
    table = _header_table(
        ("Property", "Value", "Source", "Validity range"),
        (
            (_e(PROPERTY_WORDS[entry["property"]] + use), *_value(entry), _entry_range(entry))
            for entry, use in sorted(
                ((entry, use) for entry, use in uses if use is not None),
                key=lambda item: order.index(item[0]["property"]),
            )
        ),
    )
    what = material["kind"]
    if what == "interface":
        what = f"contact of {material['alloy_id']} with {material['mold_id']}"
    unused = ""
    if others:
        names = ", ".join(f"<code>{_e(_name(entry))}</code>" for entry in others)
        unused = f'<p class="note">Also given, but not used: {names}.</p>'
    return (
        f"<h4><code>{_e(material['id'])}</code>: {_e(what)}</h4>"
        f'<p class="note">{_e(material["description"])}</p>{table}{unused}'
    )


def _name(entry: Mapping[str, Any]) -> str:
    element = entry.get("element")
    return str(entry["property"]) if element is None else f"{entry['property']} {element}"


def _value(entry: Mapping[str, Any]) -> tuple[str, str]:
    """The value of a property, with what it refers to, and its source."""
    unit = "" if entry["unit"] == "1" else entry["unit"]
    if "values" in entry:
        value = "; ".join(
            f"{_number(at_k, 'K')}: {_number(number, unit)}"
            for at_k, number in zip(entry["temperature_k"], entry["values"], strict=True)
        )
    elif unit == "K":
        value = _temperature(entry["value"])
    else:
        value = _number(entry["value"], unit)
    if entry.get("basis") is not None:
        value = f"by {_e(entry['basis'])}: {value}"
    if entry.get("at_temperature_k") is not None:
        value += f" at {_temperature(entry['at_temperature_k'])}"
    return value, _entry_source(entry)


# What else a source without a key can be: the metadata of the materials format, with their words.
_METADATA_WORDS: Final = {
    "method": "method",
    "laboratory": "laboratory",
    "instrument": "instrument",
    "sample_reference": "sample",
    "software": "software",
    "software_version": "version",
    "database": "database",
    "database_version": "version",
    "license": "license",
    "composition_reference": "composition",
    "manufacturer": "manufacturer",
    "document_title": "document",
    "document_version": "version",
    "date": "date",
    "reason": "reason",
}


def _entry_source(entry: Mapping[str, Any]) -> str:
    """The key and page, or the record of a measurement or calculation, which has no key."""
    source = entry.get("source")
    record = "; ".join(
        f"{words}: {_e(entry[name])}"
        for name, words in _METADATA_WORDS.items()
        if entry.get(name) is not None
    )
    if isinstance(source, Mapping):
        key = source["bibtex_key"]
        cited = (
            _NO_SOURCE
            if is_placeholder_key(key)
            else f"<code>{_e(key)}</code> (page: {_e(source['page'])})"
        )
    elif source is None and record:
        cited = "no source key"
    else:
        cited = _NO_SOURCE
    kind = (
        f"{str(entry['origin']).replace('_', ' ')}, {entry['confidence']} confidence, "
        f"{MATERIAL_LAYER_WORDS[entry['layer']]}"
    )
    if entry.get("overrides") is not None:
        kind += ", in place of a public value"
    return f"{cited}<br>{_e(kind)}{'; ' if record else ''}{record}"


def _entry_range(entry: Mapping[str, Any]) -> str:
    """The range of a scalar, or the temperatures that a table covers."""
    if "values" in entry:
        first_k, last_k = entry["temperature_k"][0], entry["temperature_k"][-1]
        return f"from {_number(first_k, 'K')} to {_number(last_k, 'K')}"
    valid = entry.get("valid_range")
    if valid is None:
        return _NO_RANGE
    # An open end is a text in the record, because strict JSON has no infinity.
    low, high = float(valid["min"]), float(valid["max"])
    if math.isinf(low) and math.isinf(high):
        return "no limits stated"
    unit = "" if valid["unit"] == "1" else f" {valid['unit']}"
    return _e(f"[{low!r}, {high!r}]{unit}")


# --- grid and time step -----------------------------------------------------------------


def _grid_table(run: SolidificationRun) -> str:
    grid = run.result.domain
    generation = run.provenance["grid"]["generation"]
    voxels = generation["voxels_across_thinnest_wall"]
    metal_cells = run.estimate.metal_cells
    return _table(
        [
            (
                "Voxel size",
                _size(grid.spacing_m),
            ),
            ("Voxel size set by", _e(SPACING_SOURCE_WORDS[run.provenance["spacing"]["source"]])),
            (
                "Voxels along x, y and z, with the mold",
                " x ".join(_exact(count) for count in grid.shape),
            ),
            ("Voxels in all", _exact(run.estimate.cells)),
            ("Metal voxels", "not known" if metal_cells is None else _exact(metal_cells)),
            ("Sand in whole voxels", _sides(run.domain.sand_cells, _exact)),
            ("Thinnest wall of the casting", _wall(generation)),
            (
                "Voxels across the thinnest wall",
                "not known" if voxels is None else _rounded(voxels),
            ),
        ]
    )


def _wall(generation: Mapping[str, Any]) -> str:
    """The thinnest wall; an estimate has the digits of its uncertainty, as in the report."""
    wall_m, source = generation["thinnest_wall_m"], generation["thinnest_wall_source"]
    uncertainty_m = generation["thinnest_wall_uncertainty_m"]
    if wall_m is None:
        return "not known: the program could not determine it"
    if source != "estimated":
        return f"{_length(wall_m)} ({_e(source)})"
    if not uncertainty_m:
        return f"{_length(wall_m)} (estimated, uncertainty not known)"
    number, uncertainty = format_with_uncertainty_mm(wall_m, uncertainty_m)
    return (
        f"{_mm(wall_m, number=number)} \N{PLUS-MINUS SIGN} "
        f"{_mm(uncertainty_m, number=uncertainty)} (estimated)"
    )


def _time_step_table(run: SolidificationRun) -> str:
    step = run.result.time_step
    limited = math.isfinite(step.limit_s)
    return _table(
        [
            ("Time step", f"{_seconds(step.time_step_s)}; the last one can be shorter"),
            ("Step limit", _seconds(step.limit_s) if limited else "none: no heat can flow"),
            (
                "Time step over the step limit",
                _rounded(step.safety_factor) if limited else _NOT_APPLICABLE,
            ),
            (
                "Material that sets the step limit",
                "none" if step.limiting_material is None else _e(step.limiting_material),
            ),
            ("Steps taken", _exact(step.step_count)),
        ]
    )


# --- helpers ----------------------------------------------------------------------------


def _bullets(sentences: Iterable[str]) -> str:
    return f"<ul>{''.join(f'<li>{_e(sentence)}</li>' for sentence in sentences)}</ul>"


def _seconds(time_s: float) -> str:
    return _rounded(time_s, "s")


def _time(time_s: float) -> str:
    """A time in seconds with its exact value and, from one minute on, also in minutes."""
    if time_s < _MINUTES_FROM_S:
        return _seconds(time_s)
    return f"{_seconds(time_s)}, or {_scaled(time_s, s_to_min(time_s), 's', 'min')}"


def _size(size_m: Iterable[float]) -> str:
    return _listed(f"{name} {_length(edge_m)}" for name, edge_m in zip(_AXES, size_m, strict=True))


def _temperature(temperature_k: float) -> str:
    return _scaled(temperature_k, k_to_degc(temperature_k), "K", "degC")


def _position(position_m: float, spacing_m: float) -> str:
    """A coordinate, at least as fine as the voxels."""
    return _positions((position_m,), spacing_m)[0]
