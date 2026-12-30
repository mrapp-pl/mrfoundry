"""``mrf solidify``: the printed and stored result is the one of ``run_solidification``.

Every value is FICTITIOUS (``fictitious_solidification.py``).
"""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_solidify
from mrfoundry.app.cli_args import EXIT_USAGE
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.solidification_input_file import _ROOT_KEYS, read_solidification_input_file
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.project import load_project
from mrfoundry.solid import (
    Adiabatic,
    ConductionProblem,
    Convection,
    IsolationCause,
    LiquidRegions,
    NativeUpdateStep,
    OuterConditions,
    RunSettings,
    load_solidification_result,
)
from mrfoundry.workflow import (
    BodyRole,
    CutOffPocket,
    CutOffPockets,
    MoldAssemblyBody,
    RunProgress,
    SolidificationInputs,
    SolidificationRun,
    SourcedValue,
    run_solidification,
    save_solidification_run,
)

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")

INPUTS: str = fake.INPUTS
EDGE_MM = 40.0
PROCESS_TIMEOUT_S = 120

RISER = """
[[bodies]]
name = "riser 1"
role = "riser"
file = "riser.stl"
unit = "mm"
"""
CHILL = f"""
[[bodies]]
name = "chill 1"
role = "chill"
file = "chill.stl"
unit = "mm"
material = "{fake.CHILL}"
"""
OPEN_METAL = """
[outer.open_metal]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 10.0
environment_temperature_k = 300.0
source = "FakeAir2000"
"""

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")


class Bench:
    """A folder with a project, a profile and an input file."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.folder = folder
        self.project = folder / "cube.mrcast"
        self.profile = folder / "profile"
        self.inputs = folder / "in.toml"
        self.results = folder / "r.h5"
        self._capsys = capsys
        self.write(INPUTS)

    def write(self, text: str) -> None:
        self.inputs.write_text(text, "utf-8")

    def main(self, *args: str | Path) -> tuple[int, str, str]:
        self._capsys.readouterr()
        code = cli.main([str(arg) for arg in args])
        captured = self._capsys.readouterr()
        return code, captured.out, captured.err

    def argv(self, *args: str | Path, profile: bool = True) -> list[str]:
        chosen = ("--profile", self.profile) if profile else ()
        return [
            str(arg) for arg in ("solidify", self.project, "--inputs", self.inputs, *chosen, *args)
        ]

    def solidify(self, *args: str | Path, profile: bool = True) -> tuple[int, str, str]:
        return self.main(*self.argv(*args, profile=profile))

    def error(self, *args: str | Path, profile: bool = True) -> str:
        """The text after ``error: ``; nothing else may be printed and no file written."""
        code, out, err = self.solidify(*args, profile=profile)
        assert code == cli.EXIT_ERROR, err
        assert out == ""
        assert err.startswith("error: "), err
        assert not self.results.exists()
        return err.removeprefix("error: ")


@pytest.fixture(autouse=True)
def _ctrl_c_is_not_ignored() -> Iterator[None]:
    """A shell starts a background job, such as a part of the tests in CI, with SIGINT ignored.

    The command keeps it ignored then, and so does a program that a test starts.
    """
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)


@pytest.fixture
def bench(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Bench:
    edge = EDGE_MM
    for name, bounds in {
        "cube": ((0, 0, 0), (edge, edge, edge)),
        "riser": ((10, 10, edge), (30, 30, 60)),
        "chill": ((edge, 10, 10), (50, 30, 30)),
    }.items():
        trimesh.creation.box(bounds=bounds).export(tmp_path / f"{name}.stl")
    made = Bench(tmp_path, capsys)
    fake.write_profile(made.profile)
    code, _, err = made.main("import", tmp_path / "cube.stl", "-o", made.project, "--unit", "mm")
    assert code == cli.EXIT_OK, err
    code, _, err = made.main("set-mold", made.project, "--top", "+z")
    assert code == cli.EXIT_OK, err
    code, _, err = made.main(
        "set-alloy", made.project, "--alloy", fake.ALLOY, "--profile", made.profile
    )
    assert code == cli.EXIT_OK, err
    return made


def _public_materials_dir() -> Path:
    layer = public_layer()
    assert layer is not None
    return layer.materials_dir


def _direct(
    bench: Bench, *, bodies: tuple[MoldAssemblyBody, ...] = (), **changes: object
) -> SolidificationRun:
    """A direct call with the values written out here, not read from the input file."""
    values: dict[str, object] = {
        "settings": RunSettings(end_time_s=1000.0, stop_when_solid=True),
        "sand_material": fake.SAND,
        "pour_temperature_k": SourcedValue(1000.0, ("FakePour2000",)),
        "mold_temperature_k": SourcedValue(300.0, ("FakeMold2000",)),
        "sand_thickness_m": 0.02,
        "spacing_m": 0.005,
        "bodies": bodies,
        **changes,
    }
    return run_solidification(
        load_project(bench.project),
        SolidificationInputs(**values),  # type: ignore[arg-type]
        registry=build_reader_registry(),
        resolver=ProfileResolver(
            load_profile(bench.profile, public_materials_dir=_public_materials_dir())
        ),
        update_step=NativeUpdateStep,
    )


def _mesh_body(bench: Bench, name: str, role: BodyRole, **more: object) -> MoldAssemblyBody:
    path = bench.folder / f"{role.value}.stl"
    mesh = build_reader_registry().read(path, "mm").mesh
    return MoldAssemblyBody(name, role, mesh, **more)  # type: ignore[arg-type]


def _lines(stdout: str) -> dict[str, str]:
    pairs = [line.split(": ", 1) for line in stdout.splitlines() if not line.startswith("wrote ")]
    assert len({key for key, _ in pairs}) == len(pairs), "two lines have the same label"
    return {key: value for key, value in pairs}


def _assert_same_fields(bench: Bench, expected: SolidificationRun) -> None:
    stored, direct = load_solidification_result(bench.results), expected.result
    assert stored.end_time_s == direct.end_time_s
    np.testing.assert_array_equal(stored.solidification_time_s, direct.solidification_time_s)
    np.testing.assert_array_equal(stored.domain.material_ids, direct.domain.material_ids)


# --- the result ---------------------------------------------------------------------------


def test_the_result_is_that_of_a_direct_call(bench: Bench) -> None:
    before = bench.project.read_bytes()
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    direct = _direct(bench)
    _assert_same_fields(bench, direct)
    assert bench.project.read_bytes() == before

    lines = _lines(out)
    (casting,) = direct.regions
    assert casting.last_solidification_time_s is not None
    shown = f"{casting.last_solidification_time_s:.4g} s"
    assert lines["all metal solid after"] == shown
    assert lines["casting"] == f"solid after {shown}, volume 64 cm3"
    assert lines["last place to freeze"] == "x 17.5, y 17.5, z 17.5 mm, in the casting"
    assert lines["voxel size"] == "5 x 5 x 5 mm"
    assert lines["casting volume on the voxel grid"] == (
        "64 cm3, +0.0 % from the model volume of 64 cm3"
    )
    assert lines["alloy"] == fake.ALLOY
    assert lines["pour temperature"] == (
        "1000 K (726.85 degC), from the input file, source keys: FakePour2000"
    )
    assert lines["mold temperature"] == (
        "300 K (26.85 degC), from the input file, source keys: FakeMold2000"
    )
    assert lines["input sand"] == f"{fake.SAND}, 20 mm on every side"
    assert lines["input end time"] == "1000 s, or when all metal is solid"
    assert lines["estimate cells"] == "4096, 512 of them metal"
    assert out.endswith(f"wrote {bench.results}\n")

    printed = [line.removeprefix("warning: ") for line in err.splitlines()]
    assert printed == [warning.message for warning in direct.warnings]
    stored = load_solidification_result(bench.results)
    assert [warning.message for warning in stored.warnings] == printed
    assert lines["warnings"].startswith(f"{len(printed)}, ")
    assert out.index("result: all metal is solid\n") < out.index("model: ")


def test_a_riser_with_an_open_top_and_a_chill(bench: Bench) -> None:
    bench.write(
        "mold_above_open_top_m = 0\n" + INPUTS + RISER + "open_top = true\n" + CHILL + OPEN_METAL
    )
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    direct = _direct(
        bench,
        bodies=(
            _mesh_body(bench, "riser 1", BodyRole.RISER, open_top=True),
            _mesh_body(bench, "chill 1", BodyRole.CHILL, material=fake.CHILL),
        ),
        outer=OuterConditions(open_metal=Convection(10.0, 300.0, "FakeAir2000")),
        mold_above_open_top_m=0.0,
    )
    _assert_same_fields(bench, direct)
    lines = _lines(out)
    casting, riser = direct.bodies
    assert lines["casting"] == (
        f"solid after {casting.last_solidification_time_s:.4g} s, volume 64 cm3"
    )
    assert lines["body riser 1"] == (
        f"riser, solid after {riser.last_solidification_time_s:.4g} s, volume 8 cm3"
    )
    assert lines["input up"] == "+z, the mold top of the project"
    assert lines["input mold above the open top"] == "0 mm"
    assert lines["input sand"] == (
        f"{fake.SAND}, 20 mm on every side; not used on z_max, where the mold height above the "
        "open top replaces it"
    )
    assert lines["input body riser 1"].startswith("riser, open top, 20 x 20 x 20 mm, ")
    assert lines["input body chill 1"].startswith(f"chill, {fake.CHILL}, 10 x 20 x 20 mm, ")
    assert lines["input open metal"] == (
        "10 W/(m2*K), environment 300 K (26.85 degC), source FakeAir2000"
    )
    # The warning about the warm outer sides, in the words of the input file, not of Python.
    assert 'give that side as a condition of kind "symmetry_plane"' in err
    assert "SymmetryPlane" not in err


@pytest.mark.parametrize(
    ("mold_top", "up", "expected"),
    [
        ("+z", "", "+z, the mold top of the project"),
        ("-x", "", "-x, the mold top of the project"),
        (None, "up = [0, 0, 2]\n", "+z, from the input file"),
        ("-y", "up = [0, -1, 0]\n", "-y, from the input file"),
    ],
)
def test_the_direction_that_is_up_is_named_with_its_source(
    bench: Bench, mold_top: str | None, up: str, expected: str
) -> None:
    args: list[str | Path]
    if mold_top is None:  # a project without a mold top
        bench.project = bench.folder / "new.mrcast"
        args = ["import", bench.folder / "cube.stl", "-o", bench.project, "--unit", "mm"]
        up = f'alloy_id = "{fake.ALLOY}"\n{up}'
    else:
        args = ["set-mold", bench.project, f"--top={mold_top}"]
    code, _, err = bench.main(*args)
    assert code == cli.EXIT_OK, err
    # The top of the casting itself is open: it is a cube, so every direction will do.
    bench.write(up + "open_casting_top = true\nmold_above_open_top_m = 0\n" + INPUTS + OPEN_METAL)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    assert _lines(out)["input up"] == expected


def test_without_an_open_top_the_direction_that_is_up_is_not_named(bench: Bench) -> None:
    bench.write("up = [0, 0, 1]\n" + INPUTS + RISER)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    assert "input up" not in out


def test_the_line_of_the_voxel_size_says_what_set_it(bench: Bench) -> None:
    automatic = INPUTS.replace("spacing_m = 0.005\n", "")
    assert automatic != INPUTS
    bench.write(automatic)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    text = _lines(out)["voxel size"]
    assert text.endswith(" mm (from the cell budget)")
    assert "estimate duration" in _lines(out)


# --- the values of the materials ----------------------------------------------------------

TABLE_RANGE = "from 200 to 2500 K (-73.15 to 2226.85 degC)"
CONTACT = f"contact {fake.ALLOY} with"


def _material_lines(stdout: str) -> list[str]:
    return [line for line in stdout.splitlines() if line.startswith(("material ", "contact "))]


def _change(bench: Bench, material: str, old: str, new: str) -> None:
    path = bench.profile / "materials" / f"{material}.toml"
    text = path.read_text("utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), "utf-8")


def _table_text(name: str, unit: str, points: dict[float, float], more: str = "") -> str:
    metadata: str = fake._ENTRY.format(confidence="medium")
    return (
        f'[[tables]]\nproperty = "{name}"\nunit = "{unit}"\n{more}'
        f"temperature_k = {list(points)}\nvalues = {list(points.values())}{metadata}"
    )


def _write_alloy(bench: Bench, model: str, *entries: str) -> None:
    """Replace the alloy of the profile; every value is fictitious."""
    (bench.profile / "materials" / f"{fake.ALLOY}.toml").write_text(
        f'# FICTITIOUS\nid = "{fake.ALLOY}"\ndescription = "FICTITIOUS material of a test."\n'
        f'kind = "alloy"\nfamily = "cast_steel"\n{model}\n' + "\n".join(entries),
        "utf-8",
    )


def test_the_values_of_every_material_are_shown_before_the_run(bench: Bench) -> None:
    bench.write(INPUTS + RISER + CHILL)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    assert _material_lines(out) == [
        f"material {fake.ALLOY}: alloy, solid density 1000 kg/m3, "
        "melting temperature 800 K (526.85 degC), latent heat 50000 J/kg, "
        f"specific heat 100 J/(kg*K) {TABLE_RANGE}, thermal conductivity 10 W/(m*K) {TABLE_RANGE}",
        f"material {fake.SAND}: sand, solid density 1000 kg/m3, "
        f"specific heat 1000 J/(kg*K) {TABLE_RANGE}, thermal conductivity 1 W/(m*K) {TABLE_RANGE}",
        f"material {fake.CHILL}: chill, solid density 1000 kg/m3, "
        f"specific heat 1000 J/(kg*K) {TABLE_RANGE}, thermal conductivity 50 W/(m*K) {TABLE_RANGE}",
        f"{CONTACT} {fake.SAND}: heat transfer coefficient 1000 W/(m2*K)",
        f"{CONTACT} {fake.CHILL}: heat transfer coefficient 1000 W/(m2*K)",
    ]
    code, whole, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK, err
    assert _material_lines(whole) == _material_lines(out)
    assert whole.index("contact ") < whole.index("result: ")


@pytest.mark.parametrize(
    ("material", "old", "new", "shown"),
    [
        (fake.ALLOY, "value = 50000.0", "value = 50.0", "latent heat 50 J/kg"),
        (fake.ALLOY, "value = 800.0", "value = 526.85", "temperature 526.85 K (253.7 degC)"),
        (fake.ALLOY, "value = 1000.0", "value = 1.0", "solid density 1 kg/m3"),
        (fake.SAND, "[1.0, 1.0]", "[0.5, 2.0]", "thermal conductivity 0.5 to 2 W/(m*K) from 200"),
        (f"contact_{fake.SAND}", "value = 1000.0", "value = 1.5", "coefficient 1.5 W/(m2*K)"),
    ],
)
def test_a_wrong_number_of_the_profile_is_shown(
    bench: Bench, material: str, old: str, new: str, shown: str
) -> None:
    before = bench.solidify("--estimate-only")[1]
    assert shown not in before
    _change(bench, material, old, new)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    (changed,) = set(_material_lines(out)) - set(_material_lines(before))
    assert shown in changed


def test_a_material_of_two_bodies_has_one_line(bench: Bench) -> None:
    bench.write(INPUTS + CHILL.replace(fake.CHILL, fake.SAND))
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    alloy, sand, contact = _material_lines(out)
    assert alloy.startswith(f"material {fake.ALLOY}: alloy, ")
    assert sand.startswith(f"material {fake.SAND}: sand, chill, solid density ")
    assert contact.startswith(f"{CONTACT} {fake.SAND}: ")


def test_a_core_comes_after_the_sand_under_its_own_role(bench: Bench) -> None:
    core = CHILL.replace('"chill 1"', '"core 1"').replace('role = "chill"', 'role = "core"')
    second = core.replace("core 1", "core 2").replace("chill.stl", "second.stl")
    trimesh.creation.box(bounds=((10, 10, -10), (30, 30, 0))).export(bench.folder / "second.stl")
    bench.write(INPUTS + core + second)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    # The id of the core comes before that of the sand in the alphabet.
    assert [line.split(", solid")[0] for line in _material_lines(out)[:3]] == [
        f"material {fake.ALLOY}: alloy",
        f"material {fake.SAND}: sand",
        f"material {fake.CHILL}: core",
    ]


def test_a_chill_that_does_not_touch_the_metal_has_no_contact_line(bench: Bench) -> None:
    trimesh.creation.box(bounds=((45, 10, 10), (55, 30, 30))).export(bench.folder / "chill.stl")
    bench.write(INPUTS + CHILL)
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    labels = [line.split(": ")[0] for line in _material_lines(out)]
    assert labels == [
        f"material {fake.ALLOY}",
        f"material {fake.SAND}",
        f"material {fake.CHILL}",
        f"{CONTACT} {fake.SAND}",
    ]


@pytest.mark.parametrize("basis", ["mass", "volume"])
def test_a_solid_fraction_table_shows_where_the_metal_freezes(bench: Bench, basis: str) -> None:
    melting = fake._property("melting_temperature_k", 800.0)
    liquid = fake._property("density_solid_kg_per_m3", 900.0).replace("_solid_", "_liquid_")
    _write_alloy(
        bench,
        'thermal_model = "cp_latent"',
        fake._property("density_solid_kg_per_m3", 1000.0),
        liquid,
        melting.replace("melting", "liquidus"),
        melting.replace("melting", "solidus").replace("800.0", "500.0"),
        fake._property("latent_heat_j_per_kg", 5.0e4),
        _table_text(
            "solid_fraction",
            "1",
            {200.0: 1.0, 700.0: 1.0, 750.0: 0.4, 800.0: 0.0, 2500.0: 0.0},
            f'basis = "{basis}"\n',
        ),
        _table_text(
            "specific_heat_j_per_kg_k", "J/(kg*K)", {200.0: 90.0, 900.0: 130.0, 2500.0: 110.0}
        ),
        fake._table("thermal_conductivity_w_per_m_k", 10.0),
    )
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    alloy = _material_lines(out)[0]
    assert f"solid fraction 1 to 0 by {basis} from 700 to 800 K (426.85 to 526.85 degC)" in alloy
    assert f"specific heat 90 to 130 J/(kg*K) {TABLE_RANGE}" in alloy
    # The run freezes the metal by the table; the solidus of 500 K does not change its time.
    assert "liquidus 800 K (526.85 degC) only for checks, " in alloy
    assert "solidus 500 K (226.85 degC) only for checks, " in alloy
    # The run uses the liquid density only to convert a fraction by volume.
    assert ("liquid density 900 kg/m3" in alloy) == (basis == "volume")


def test_an_alloy_with_an_enthalpy_table_shows_its_liquidus_and_solidus(bench: Bench) -> None:
    melting = fake._property("melting_temperature_k", 800.0)
    _write_alloy(
        bench,
        'thermal_model = "enthalpy"\nreference_temperature_k = 200.0',
        fake._property("density_solid_kg_per_m3", 1000.0),
        melting.replace("melting", "liquidus"),
        melting.replace("melting", "solidus").replace("800.0", "700.0"),
        _table_text(
            "enthalpy_j_per_kg",
            "J/kg",
            {200.0: 0.0, 700.0: 5.0e4, 800.0: 1.1e5, 2500.0: 2.8e5},
        ),
        fake._table("thermal_conductivity_w_per_m_k", 10.0),
    )
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err
    assert _material_lines(out)[0] == (
        f"material {fake.ALLOY}: alloy, solid density 1000 kg/m3, liquidus 800 K (526.85 degC), "
        f"solidus 700 K (426.85 degC), enthalpy 0 to 280000 J/kg {TABLE_RANGE}, "
        f"thermal conductivity 10 W/(m*K) {TABLE_RANGE}"
    )


THERMOCOUPLES = """
[[thermocouples]]
name = "middle"
position_m = [0.0175, 0.0175, 0.0175]

[[thermocouples]]
name = "beside"
position_m = [0.0525, 0.0175, 0.0175]
"""


def test_a_thermocouple_says_which_material_it_lies_in(bench: Bench) -> None:
    bench.write(INPUTS + THERMOCOUPLES)
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    assert "note: " not in err
    lines = _lines(out)
    assert lines["input thermocouple beside"] == "x 52.5, y 17.5, z 17.5 mm"
    records = load_solidification_result(bench.results).thermocouples
    assert [record.material for record in records] == [fake.ALLOY, fake.SAND]
    for record in records:
        highest_k, last_k = record.temperature_k.max(), record.temperature_k[-1]
        assert lines[f"thermocouple {record.name}"] == (
            f"in {record.material}, highest {highest_k:.4g} K ({highest_k - 273.15:.4g} degC), "
            f"at the end {last_k:.4g} K ({last_k - 273.15:.4g} degC)"
        )


def test_curves_and_fields_that_no_file_keeps_are_named(bench: Bench) -> None:
    for more in (THERMOCOUPLES, ""):
        bench.write(("" if more else "output_times_s = [1.0]\n") + INPUTS + more)
        code, _, err = bench.solidify("--no-file", "--yes")
        assert code == cli.EXIT_OK, err
        assert "note: without a results file (-o) the curves of the thermocouples" in err


def test_two_castings_in_one_model_have_one_time_and_a_warning(bench: Bench) -> None:
    small = trimesh.creation.box(bounds=((0, 0, 0), (20, 20, 20)))
    large = trimesh.creation.box(bounds=((60, 0, 0), (100, 40, 40)))
    (small + large).export(bench.folder / "two.stl")
    trimesh.creation.box(bounds=((0, 0, 20), (20, 20, 45))).export(bench.folder / "riser.stl")
    model = bench.folder / "two.stl"
    for args in (
        ("import", model, "-o", bench.project, "--unit", "mm", "--force"),
        ("set-mold", bench.project, "--top", "+z"),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        code, _, err = bench.main(*args)
        assert code == cli.EXIT_OK, err
    bench.write(INPUTS + RISER)
    code, out, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK, err
    [warning] = [line for line in err.splitlines() if "separate bodies" in line]
    assert warning.startswith("warning: the model of the casting holds 2 separate bodies. ")
    [note] = [line for line in out.splitlines() if line.startswith("note on body ")]
    assert note.endswith("the casting that this riser feeds may have been solid first")
    # What the warning says: the riser of the small casting is compared with the large one.
    assert "before the casting" in _lines(out)["note on body riser 1"]


def _riser(name: str) -> str:
    return RISER.replace("riser 1", name).replace("riser.stl", f"{name}.stl")


def test_each_riser_has_its_own_time(bench: Bench) -> None:
    for name, bounds in {
        "small": ((0, 0, EDGE_MM), (10, 10, 50)),
        "large": ((20, 10, EDGE_MM), (40, 30, 70)),
        "pin": ((1, 30, EDGE_MM), (2, 31, 41)),  # lies between the centers of the voxels
    }.items():
        trimesh.creation.box(bounds=bounds).export(bench.folder / f"{name}.stl")
    bench.write(INPUTS + "".join(_riser(name) for name in ("small", "large", "pin")))
    code, out, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK, err
    lines = _lines(out)
    seconds = {}
    for name, volume in {"small": "1", "large": "12"}.items():
        kind, time, shown_volume = lines[f"body {name}"].split(", ")
        assert (kind, shown_volume) == ("riser", f"volume {volume} cm3")
        seconds[name] = float(time.removeprefix("solid after ").removesuffix(" s"))
    assert 0.0 < seconds["small"] < seconds["large"]
    assert lines["body pin"] == "riser, no voxel on this grid, so no time"
    assert "pin" in err  # the domain warns about it
    assert "risers" not in lines
    # A line for each riser that was solid before the casting, in the numbers of the lines above.
    casting_s = lines["casting"].split(", ")[0].removeprefix("solid after ")
    early = {label: text for label, text in lines.items() if label.startswith("note on body ")}
    assert early == {
        f"note on body {name}": f"riser {name!r} was solid after {time_s:.4g} s, before the "
        f"casting ({casting_s}): from then on it feeds nothing"
        for name, time_s in seconds.items()
        if time_s < float(casting_s.removesuffix(" s"))
    }
    assert "note on body small" in early


def _crossed_bar(path: Path) -> None:
    """A closed bar of 10 x 10 mm whose last arm runs through its first one."""
    points = np.array([(0, 0, 5), (60, 0, 5), (60, 40, 5), (30, 40, 5), (30, -20, 5)], dtype=float)
    steps = np.diff(points, axis=0)
    steps /= np.linalg.norm(steps, axis=1)[:, None]
    sides = np.cross((0.0, 0.0, 1.0), steps)
    rings = []
    for k, point in enumerate(points):
        before, after = sides[max(k - 1, 0)], sides[min(k, len(sides) - 1)]
        side = (before + after) / (1.0 + before @ after)
        rings += [
            point + 5.0 * (x * side + np.array((0.0, 0.0, z)))
            for x, z in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
    faces = [(0, 2, 1), (0, 3, 2)]
    for k in range(4 * (len(points) - 1)):
        far = k + 1 if k % 4 < 3 else k - 3
        faces += [(k, far, far + 4), (k, far + 4, k + 4)]
    last = 4 * (len(points) - 1)
    faces += [(last, last + 1, last + 2), (last, last + 2, last + 3)]
    mesh = trimesh.Trimesh(np.array(rings), np.array(faces), process=False)
    if mesh.volume < 0.0:
        mesh.invert()
    mesh.export(path)


def test_a_body_that_runs_through_itself_gives_a_warning_and_fills_the_place_once(
    bench: Bench,
) -> None:
    # Unlike `mrf gating`, which needs the volume of the surface: 190 mm of bar of 1 cm2 give
    # 19 cm3 there, of which the crossing of 1 cm3 is counted twice.
    _crossed_bar(bench.folder / "bar.stl")
    code, _, err = bench.main(
        "import", bench.folder / "bar.stl", "-o", bench.project, "--unit", "mm", "--force"
    )
    assert code == cli.EXIT_OK, err
    bench.write(f'alloy_id = "{fake.ALLOY}"\n' + INPUTS)
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    assert err.count("the surface runs through itself") == 1
    assert _lines(out)["casting"].endswith(", volume 18 cm3")
    stored = [warning.message for warning in load_solidification_result(bench.results).warnings]
    assert sum("the surface runs through itself" in message for message in stored) == 1


def test_the_warning_names_the_body_that_runs_through_itself(bench: Bench) -> None:
    _crossed_bar(bench.folder / "riser.stl")
    bench.write(INPUTS + RISER)
    _, _, err = bench.solidify("--estimate-only")
    (line,) = [line for line in err.splitlines() if "the surface runs through itself" in line]
    assert line.startswith("warning: riser 1: ")


def test_the_file_holds_the_warnings_of_the_models_of_the_bodies(bench: Bench) -> None:
    path = bench.folder / "riser.stl"
    box = trimesh.creation.box(bounds=((10, 10, EDGE_MM), (30, 30, 60)))
    box.invert()
    box.export(path)
    bench.write(INPUTS + RISER)
    code, _, err = bench.solidify("-o", bench.results, "--yes")
    printed = [line.removeprefix("warning: ") for line in err.splitlines()]
    assert code == cli.EXIT_OK, err
    assert printed[0].startswith("riser 1: ")
    stored = load_solidification_result(bench.results)
    assert [warning.message for warning in stored.warnings] == printed


def test_half_a_casting_with_a_plane_of_symmetry_keeps_the_time_of_the_whole(bench: Bench) -> None:
    trimesh.creation.box(bounds=((0, 0, 0), (20, 40, 40))).export(bench.folder / "half.stl")
    whole = _lines(bench.solidify("--no-file", "--yes")[1])
    code, _, err = bench.main(
        "import", bench.folder / "half.stl", "-o", bench.project, "--unit", "mm", "--force"
    )
    assert code == cli.EXIT_OK, err
    sides = "sand_thickness_m = [[0.02, 0], [0.02, 0.02], [0.02, 0.02]]"
    bench.write(
        f'alloy_id = "{fake.ALLOY}"\n'
        + INPUTS.replace("sand_thickness_m = 0.02", sides)
        + '[outer.sides.x_max]\nkind = "symmetry_plane"\n'
    )
    half = _lines(bench.solidify("--no-file", "--yes")[1])
    assert half["all metal solid after"] == whole["all metal solid after"]
    assert half["casting"].endswith("volume 32 cm3")
    assert half["casting size on the voxel grid"] == "20 x 40 x 40 mm"
    assert half["input side x_max"] == "plane of symmetry"
    assert half["input sand"] == (
        f"{fake.SAND}, x 20 / 0, y 20 / 20, z 20 / 20 mm (minimum / maximum side)"
    )


def _import(bench: Bench, *solids: trimesh.Trimesh) -> None:
    model = trimesh.util.concatenate(solids)
    model.export(bench.folder / "other.stl")  # type: ignore[no-untyped-call]
    code, _, err = bench.main(
        "import", bench.folder / "other.stl", "-o", bench.project, "--unit", "mm", "--force"
    )
    assert code == cli.EXIT_OK, err
    bench.write(f'alloy_id = "{fake.ALLOY}"\n' + INPUTS)


@pytest.mark.parametrize(
    ("radius_mm", "height_mm", "spacing_m"), [(11.0, 40.0, 0.005), (143.0, 277.0, 0.03)]
)
def test_the_volume_on_the_grid_stands_beside_that_of_mrf_info(
    bench: Bench, radius_mm: float, height_mm: float, spacing_m: float
) -> None:
    # The voxels make the round bar larger or smaller than it is drawn. The larger one holds more
    # than 10000 cm3, where mrf info writes more digits than the result does.
    _import(bench, trimesh.creation.cylinder(radius=radius_mm, height=height_mm, sections=64))
    given = bench.inputs.read_text(encoding="utf-8")
    assert "spacing_m = 0.005" in given
    bench.write(
        given.replace("spacing_m = 0.005", f"spacing_m = {spacing_m}").replace(
            "end_time_s = 1000.0", "end_time_s = 10.0"
        )
    )
    lines = _lines(bench.solidify("--no-file", "--yes")[1])
    grid, text = lines["casting volume on the voxel grid"].split(" cm3, ")
    deviation, model = text.split(" % from the model volume of ")
    code, info, err = bench.main("info", bench.project)
    assert code == cli.EXIT_OK, err
    assert f"volume: {model}" in [line.strip() for line in info.splitlines()]
    assert lines["casting"].endswith(f"volume {grid} cm3")
    expected = 100.0 * (float(grid) / float(model.removesuffix(" cm3")) - 1.0)
    assert abs(expected) > 1.0
    assert float(deviation) == pytest.approx(expected, abs=0.1)
    # The estimate alone says it too, before any time is spent on the run.
    estimate = _lines(bench.solidify("--estimate-only")[1])
    assert estimate["casting volume on the voxel grid"] == lines["casting volume on the voxel grid"]


def test_a_model_without_a_known_volume_has_no_comparison(bench: Bench) -> None:
    # Two blocks that overlap: the surface counts the common part twice.
    _import(
        bench,
        trimesh.creation.box(bounds=((0, 0, 0), (40, 40, 40))),
        trimesh.creation.box(bounds=((20, 0, 0), (60, 40, 40))),
    )
    code, out, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK, err
    assert _lines(out)["casting volume on the voxel grid"] == (
        "96 cm3; volume of the model not available (see the warnings)"
    )
    assert "intersect or lie inside one another" in err


_UPPER_SIDES = {"-x": "x_min", "+x": "x_max", "-y": "y_min", "+z": "z_max"}


@pytest.mark.parametrize("up", _UPPER_SIDES)
def test_the_sand_line_names_the_side_where_a_mold_height_replaces_it(
    bench: Bench, up: str
) -> None:
    # The top of the casting itself is open: it is a cube, so every direction will do.
    code, _, err = bench.main("set-mold", bench.project, f"--top={up}")
    assert code == cli.EXIT_OK, err
    sides = "[[0.02, 0.02], [0.02, 0.02], [0.02, 0.04]]"
    given = "open_casting_top = true\n" + INPUTS.replace(
        "sand_thickness_m = 0.02", f"sand_thickness_m = {sides}"
    )
    typed = f"{fake.SAND}, x 20 / 20, y 20 / 20, z 20 / 40 mm (minimum / maximum side)"
    for height, expected in (
        ("", typed),
        (
            "mold_above_open_top_m = 0.01\n",
            f"{typed}; not used on {_UPPER_SIDES[up]}, where the mold height above the open top "
            "replaces it",
        ),
    ):
        bench.write(height + given + OPEN_METAL)
        code, out, err = bench.solidify("--estimate-only")
        assert code == cli.EXIT_OK, err
        assert _lines(out)["input sand"] == expected


def test_the_temperatures_can_come_from_the_profile(bench: Bench) -> None:
    expected = _lines(bench.solidify("--no-file", "--yes")[1])
    bench.profile = fake.write_profile(bench.folder / "with_temperatures", temperatures=True)
    bench.write("\n".join(line for line in INPUTS.splitlines() if "temperature_k" not in line))
    code, out, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK, err
    lines = _lines(out)
    assert lines["input pour temperature"].startswith("not in the input file; the value of the")
    assert lines["pour temperature"].startswith("1000 K (726.85 degC), from the foundry profile, ")
    assert lines["casting"] == expected["casting"]
    warnings = err.splitlines()
    assert len(set(warnings)) == len(warnings) == int(lines["warnings"].split(",")[0])


def test_a_run_that_ends_before_all_metal_is_solid(bench: Bench) -> None:
    bench.write(INPUTS.replace("end_time_s = 1000.0", "end_time_s = 2.0"))
    code, out, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK
    lines = _lines(out)
    assert lines["result"] == "INCOMPLETE, the run ended before all metal was solid"
    assert lines["all metal solid after"].startswith("not reached; ")
    assert lines["all metal solid after"].endswith(" % of the metal was not solid at 2 s")
    assert "last place to freeze" not in lines
    assert "was not fully solid when the run ended" in err


def test_more_threads_do_not_change_the_result(bench: Bench) -> None:
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--threads", "2")
    assert code == cli.EXIT_OK, err
    _assert_same_fields(bench, _direct(bench))


@pytest.mark.parametrize(("options", "threads"), [((), 1), (("--threads", "2"), 2)])
def test_the_run_has_one_thread_unless_another_number_is_given(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, options: tuple[str, ...], threads: int
) -> None:
    used: list[int] = []

    class Recorded(NativeUpdateStep):
        def __init__(self, problem: ConductionProblem, *, threads: int = 0) -> None:
            used.append(threads)
            super().__init__(problem, threads=threads)

    monkeypatch.setattr("mrfoundry.solid.NativeUpdateStep", Recorded)
    code, _, err = bench.solidify("--no-file", "--yes", *options)
    assert code == cli.EXIT_OK, err
    assert set(used) == {threads}


# --- before the run -----------------------------------------------------------------------


def test_everything_that_is_missing_is_named_at_once(bench: Bench) -> None:
    bench.write("")
    message = bench.error("--no-file", "--yes")
    assert message.startswith(f"inputs are missing in {bench.inputs} (there are no defaults; ")
    assert f"foundry profile '{bench.profile}'" in message
    names = [line[2:].split(":")[0] for line in message.splitlines()[1:]]
    assert names == [
        "end_time_s",
        "sand_material",
        "pour_temperature_k",
        "mold_temperature_k",
        "sand_thickness_m",
    ]


def test_without_a_profile_the_materials_are_missing(bench: Bench) -> None:
    message = bench.error("--no-file", "--yes", profile=False)
    assert "given with --profile" in message
    assert fake.ALLOY in message
    assert fake.SAND in message


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (INPUTS + "typo = 1", "typo: unknown key"),
        (INPUTS + RISER + "end_time_s = 1", "bodies[1].end_time_s: stands below a table heading"),
        (INPUTS + RISER.replace("[[bodies]]", "[bodies]"), "bodies: write [[bodies]] with double"),
        (
            "mold_temperature_k = 300",
            'mold_temperature_k: write { value = 300, source_keys = ["..."] }',
        ),
        (
            INPUTS.replace("= 0.02", "= [[0.02, 0], [0.02, 0.02], [0.02, 0.02]]"),
            'give outer.sides a condition of kind "symmetry_plane"',
        ),
        (INPUTS + RISER.replace('"mm"', '"m"'), "check the unit of every body"),
        (INPUTS.replace("0.005", '"5 mm"'), "spacing_m: must be a number, not a string"),
        (INPUTS.replace("1000.0, source", "726.85, source"), "in K, not in degC"),
        (INPUTS.replace("300.0", "26.85"), "in K, not in degC"),
        (INPUTS.replace("0.02", "20"), "and spacing_m and sand_thickness_m (both in meters) in"),
        (INPUTS + RISER + "open_top = true", "- outer.open_metal: the condition of the open top"),
        (INPUTS + RISER.replace("riser.stl", "none.stl"), "bodies[1].file: file not found"),
        (INPUTS + RISER.replace('unit = "mm"', ""), "bodies[1].unit: missing"),
        (INPUTS + CHILL.replace(fake.CHILL, "unknown_chill"), "unknown_chill"),
        (
            INPUTS + '[[thermocouples]]\nname = "t"\nposition_m = [9, 9, 9]',
            "thermocouple 't' at (9.0, 9.0, 9.0) m is outside the domain",
        ),
    ],
)
def test_an_input_that_cannot_be_used(bench: Bench, text: str, message: str) -> None:
    bench.write(text)
    found = bench.error("-o", bench.results, "--yes")
    assert message in found
    assert str(bench.inputs) in found


def test_a_missing_contact_coefficient_is_named(bench: Bench) -> None:
    bench.profile = fake.write_profile(bench.folder / "no_contact", contact=False)
    message = bench.error("--no-file", "--yes")
    assert message.startswith("inputs are missing")
    assert fake.SAND in message.split("\n", 1)[1]


def test_files_that_cannot_be_read(bench: Bench) -> None:
    bench.inputs.unlink()
    assert str(bench.inputs) in bench.error("--no-file", "--yes")
    bench.write(INPUTS)
    bench.profile = bench.folder / "no profile"
    assert "no profile" in bench.error("--no-file", "--yes")
    bench.project = bench.folder / "none.mrcast"
    assert bench.error("--no-file", "--yes").startswith("project file not found: ")


def test_a_damaged_project_is_one_error(bench: Bench) -> None:
    bench.project.write_bytes(bench.project.read_bytes()[:200])
    assert len(bench.error("--no-file", "--yes").splitlines()) == 1


def test_the_temperatures_without_a_source_share_one_line(bench: Bench) -> None:
    bench.write(INPUTS.replace('["FakePour2000"]', "[]").replace('["FakeMold2000"]', "[]"))
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    (line,) = [line for line in err.splitlines() if "without a source" in line]
    assert "these 2 values were given" in line
    assert "pour temperature (pour_temperature_k), mold temperature (mold_temperature_k)" in line
    assert _lines(out)["warnings"].split(",")[0] == str(len(err.splitlines()))


def test_the_estimate_alone_starts_nothing(bench: Bench) -> None:
    code, out, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK
    lines = _lines(out)
    assert lines["warnings"] == str(len(err.splitlines()))
    assert list(lines)[-6:] == [
        "voxel size",
        "estimate cells",
        "estimate memory",
        "estimate time steps",
        "estimate duration",
        "warnings",
    ]
    assert lines["estimate duration"].startswith("at most about ")
    bench.write("stop_when_solid = false\n" + INPUTS)
    fixed = _lines(bench.solidify("--estimate-only")[1])
    assert fixed["estimate duration"].startswith("about ")
    assert fixed["input end time"] == "1000 s"


@pytest.mark.parametrize("more", [("--yes",), ("--yes", "--force"), ("--estimate-only",)])
@pytest.mark.parametrize(
    ("limit", "reason", "unknown"),
    [
        (("--max-minutes", "0.00001"), "above the limit of 0.0006 s", ()),
        (  # the cells alone take 0.384 MB, with the metal it is 0.404 MB
            ("--max-memory-mb", "0.39"),
            "above the limit of 0.39 MB",
            ("estimate time steps", "estimate duration"),
        ),
    ],
)
def test_a_run_above_a_limit_is_refused_after_the_lines_before_the_run(
    bench: Bench,
    limit: tuple[str, str],
    reason: str,
    unknown: tuple[str, ...],
    more: tuple[str, ...],
) -> None:
    bench.write(INPUTS + RISER)
    _, allowed, warnings = bench.solidify("--estimate-only")
    expected = _lines(allowed)
    output = () if "--estimate-only" in more else ("-o", bench.results)
    code, out, err = bench.solidify(*output, *more, *limit)
    assert code == cli.EXIT_ERROR
    assert not bench.results.exists()
    assert warnings  # the draft profile
    shown, _, error = err.partition("error: the solidification run was not started: ")
    if unknown:  # the solver takes no step, so its warnings about the inputs are not known
        assert shown
        assert warnings.startswith(shown)
    else:
        assert shown == warnings
    assert len(error.splitlines()) == 1
    assert reason in error
    assert "bytes" not in error
    lines = _lines(out)
    left_out = ("warnings", *unknown)
    assert list(lines) == [label for label in expected if label not in left_out]
    for label in lines:
        if label not in ("estimate memory", "estimate duration"):
            assert lines[label] == expected[label]


@pytest.mark.parametrize("more", [("--yes",), ("--yes", "--force"), ("--estimate-only",)])
@pytest.mark.parametrize(
    ("limit_mb", "reason"),
    [
        ("0.005", "the voxel grid of the casting has 1000 cells"),
        ("0.1", "it needs at least about 0.384 MB of memory for 5120 cells"),
    ],
    ids=["the grid", "the domain"],
)
def test_a_run_refused_before_its_domain_shows_its_inputs(
    bench: Bench, limit_mb: str, reason: str, more: tuple[str, ...]
) -> None:
    bench.write(INPUTS + RISER)
    _, allowed, warnings = bench.solidify("--estimate-only")
    output = () if "--estimate-only" in more else ("-o", bench.results)
    code, out, err = bench.solidify(*output, *more, "--max-memory-mb", limit_mb)
    assert code == cli.EXIT_ERROR
    assert not bench.results.exists()
    shown, _, error = err.partition("error: the solidification run was not started: ")
    assert "is a draft" in shown  # the profile
    assert warnings.startswith(shown)
    assert len(error.splitlines()) == 1
    assert error.startswith(reason)
    assert f"above the limit of {limit_mb} MB" in error
    # Materials, contacts, sizes and the estimate need the domain.
    assert out.splitlines() == [
        *(line for line in allowed.splitlines() if line.startswith("input ")),
        "input voxel spacing: 5 mm",
    ]
    assert "input body riser 1" in _lines(out)


def test_a_refused_run_shows_the_given_wall_and_the_warnings_of_the_bodies(bench: Bench) -> None:
    text = INPUTS.replace("spacing_m = 0.005\n", "thinnest_wall_m = 0.04\n")
    assert text != INPUTS
    bench.write(text + RISER.replace('unit = "mm"', 'unit = "m"'))  # a riser of 20 m
    code, out, err = bench.solidify("--estimate-only", "--max-memory-mb", "0.001")
    assert code == cli.EXIT_ERROR
    assert "input thinnest wall: 40 mm" in out.splitlines()
    assert "input voxel spacing" not in out
    warnings = [line for line in err.splitlines() if line.startswith("warning: ")]
    assert any("riser 1" in line for line in warnings)


def test_a_refused_run_says_what_set_the_voxel_size(bench: Bench) -> None:
    bench.write(INPUTS.replace("spacing_m = 0.005\n", ""))
    code, out, _ = bench.solidify("--estimate-only", "--max-minutes", "0.00001")
    assert code == cli.EXIT_ERROR
    assert _lines(out)["voxel size"].endswith(" mm (from the cell budget)")


def test_a_run_refused_before_its_domain_does_not_name_the_side_of_an_open_top(
    bench: Bench,
) -> None:
    bench.write("mold_above_open_top_m = 0\n" + INPUTS + RISER + "open_top = true\n" + OPEN_METAL)
    code, out, _ = bench.solidify("--estimate-only", "--max-memory-mb", "0.1")
    assert code == cli.EXIT_ERROR
    lines = _lines(out)
    assert lines["input sand"] == (
        f"{fake.SAND}, 20 mm on every side; not used above the open top, where the mold height "
        "replaces it"
    )
    assert lines["input mold above the open top"] == "0 mm"
    assert "input up" not in lines


@posix_only
def test_the_lines_before_the_run_come_before_the_refusal(bench: Bench) -> None:
    done = _process(bench, "--no-file", "--yes", "--max-minutes", "0.00001", shell="2>&1")
    kinds = [line.split(" ", 1)[0] for line in done.stdout.splitlines()]
    assert done.returncode == cli.EXIT_ERROR
    assert list(dict.fromkeys(kinds)) == [
        "warning:",
        "input",
        "material",
        "contact",
        "casting",
        "voxel",
        "estimate",
        "error:",
    ]


def test_a_terminal_hears_the_memory_of_the_estimate_before_it_is_taken(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines: list[str] = []
    monkeypatch.setattr(cli_solidify, "print_progress", lambda text, err, **_: lines.append(text))
    code, out, _ = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK
    (line,) = [line for line in lines if "memory" in line]
    assert lines[lines.index(line) - 1] == "estimating the run..."
    said = float(line.split("up to ")[1].split(" MB")[0])
    # The cooling curves are not counted yet: their length follows from the steps.
    assert 0.0 < said <= float(_lines(out)["estimate memory"].split(" ")[0])


@pytest.mark.parametrize(
    "options",
    [
        ("--yes",),
        ("--no-file", "--estimate-only"),
        ("--no-file", "--yes", "--threads", "0"),
        ("--no-file", "--yes", "--threads", "two"),
        ("--no-file", "--yes", "--max-minutes", "0"),
        ("--no-file", "--yes", "--max-memory-mb", "nan"),
    ],
)
def test_a_wrong_command_line(bench: Bench, options: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as caught:
        bench.solidify(*options)
    assert caught.value.code == EXIT_USAGE


# --- the question -------------------------------------------------------------------------


def test_without_a_terminal_the_question_is_an_error_before_any_work(bench: Bench) -> None:
    bench.inputs.unlink()  # not even read
    code, out, err = bench.solidify("--no-file")
    assert (code, out) == (EXIT_USAGE, "")
    assert "--yes" in err
    assert "--estimate-only" in err


@pytest.mark.parametrize(
    ("answer", "starts"),
    [("y\n", True), ("YES\n", True), ("\n", False), ("n\n", False), ("", False)],
)
def test_the_question(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, answer: str, starts: bool
) -> None:
    monkeypatch.setattr(cli_solidify, "_can_ask", lambda err: True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    code, out, err = bench.solidify("-o", bench.results)
    assert "start the run? [y/N] " in err
    assert "estimate duration: " in out
    assert bench.results.exists() == starts
    assert ("all metal solid after" in out) == starts
    assert code == (cli.EXIT_OK if starts else cli.EXIT_ERROR)
    assert out.endswith("not started\n") != starts


# --- the results file ---------------------------------------------------------------------


def test_an_existing_results_file_is_kept_without_force(bench: Bench) -> None:
    bench.results.write_text("mine")
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert "--force" in err
    assert bench.results.read_text() == "mine"
    assert bench.solidify("-o", bench.results, "--yes", "--force")[0] == cli.EXIT_OK
    load_solidification_result(bench.results)


@pytest.mark.parametrize("name", ["cube.mrcast", "in.toml", "riser.stl"])
def test_the_results_file_never_replaces_an_input(bench: Bench, name: str) -> None:
    bench.write(INPUTS + RISER)
    path = bench.folder / name
    before = path.read_bytes()
    bench.error("-o", path, "--yes", "--force")
    assert path.read_bytes() == before


def test_a_folder_that_does_not_exist_is_an_error_before_the_run(bench: Bench) -> None:
    assert "none" in bench.error("-o", bench.folder / "none" / "r.h5", "--yes")


def test_without_h5py_only_the_results_file_is_refused(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mrfoundry.solid.results_file.h5py", None)  # as after a failed import
    message = bench.error("-o", bench.results, "--yes")
    assert "has no h5py" in message
    assert "--no-file" in message
    assert bench.solidify("--no-file", "--yes")[0] == cli.EXIT_OK


def test_without_mrf_solid_there_is_one_clear_error(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(sys.modules, "mrfoundry.app.solidification_input_file", raising=False)
    monkeypatch.setitem(sys.modules, "mrfoundry.solid", None)
    message = bench.error("--no-file", "--yes")
    assert message.startswith("the solidification simulation needs the package mrf-solid")


def test_a_result_that_cannot_be_saved_is_still_printed(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(result: object, path: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", full)
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_ERROR
    assert "all metal solid after: " in out
    assert "wrote" not in out
    assert (
        err.splitlines()[-1]
        == f"error: the results file {bench.results} was not written: disk full"
    )


# --- the pockets --------------------------------------------------------------------------


def _pocket(cause: IsolationCause, **more: object) -> CutOffPocket:
    given: dict[str, object] = {
        "cause": cause,
        "time_s": 2.5,
        "center_m": (0.0125, 0.0175, 0.0225),
        "cell_count": 40,
        "volume_m3": 5e-6,
        "casting_share": 0.078125,
        "connected_again_s": None,
        **more,
    }
    return CutOffPocket(**given)  # type: ignore[arg-type]


def test_a_riser_that_froze_first_leaves_a_pocket(bench: Bench) -> None:
    bench.write(INPUTS + RISER)
    code, plain, plain_err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, plain_err
    assert "pocket" not in plain
    without = load_solidification_result(bench.results)
    code, out, err = bench.solidify("-o", bench.results, "--yes", "--force", "--pockets")
    assert code == cli.EXIT_OK, err
    lines = _lines(out)
    assert lines["pockets"].startswith("1 cut off from every riser while not solid; places to look")
    text = lines["pocket 1"]
    riser_s = lines["body riser 1"].split(", ")[1].removeprefix("solid after ").removesuffix(" s")
    found = re.fullmatch(
        r"at (.*) s, near x (.*), y (.*), z (.*) mm, (.*) cm3 not solid \((.*) % of the casting\), "
        r"the riser it was connected to was solid first",
        text,
    )
    assert found is not None, text
    # The step in which the last cell of the riser became solid, and never before it.
    assert 0.0 <= float(found[1]) - float(riser_s) < 0.03
    assert all(0.0 < float(found[axis]) < EDGE_MM for axis in (2, 3, 4))
    assert float(found[6]) == pytest.approx(100.0 * float(found[5]) / 64.0, abs=0.06)
    # The same run otherwise; the pockets are not in the file.
    for name in ("result", "casting", "all metal solid after", "last place to freeze", "warnings"):
        assert _lines(plain)[name] == lines[name]
    assert err == plain_err
    stored = load_solidification_result(bench.results)
    np.testing.assert_array_equal(stored.solidification_time_s, without.solidification_time_s)
    assert list(stored.provenance["observers"]) == ["liquid_regions"]


def test_the_estimate_counts_the_memory_of_the_pockets(bench: Bench) -> None:
    fine = INPUTS.replace("spacing_m = 0.005", "spacing_m = 0.0025")
    assert fine != INPUTS
    bench.write(fine + RISER)
    memory = []
    for options in ((), ("--pockets",)):
        code, out, err = bench.solidify("--estimate-only", *options)
        assert code == cli.EXIT_OK, err
        assert "\npocket" not in out
        memory.append(float(_lines(out)["estimate memory"].removesuffix(" MB")))
    assert memory[0] < memory[1]


def test_without_a_riser_there_are_no_pockets_to_list(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mrfoundry.solid.LiquidRegions", None)  # nothing is followed
    code, out, err = bench.solidify("--no-file", "--yes", "--pockets")
    assert code == cli.EXIT_OK, err
    assert _lines(out)["pockets"] == (
        "not listed, because there is no riser: all metal is without one from the start"
    )


def test_a_riser_without_a_voxel_is_no_riser(bench: Bench) -> None:
    trimesh.creation.box(bounds=((1, 30, EDGE_MM), (2, 31, 41))).export(bench.folder / "pin.stl")
    bench.write(INPUTS + _riser("pin"))
    code, out, err = bench.solidify("--no-file", "--yes", "--pockets")
    assert code == cli.EXIT_OK, err
    assert "there is no riser" in _lines(out)["pockets"]
    bench.write(INPUTS.replace("end_time_s = 1000.0", "end_time_s = 1.0") + _riser("pin"))
    code, out, err = bench.solidify("--no-file", "--yes", "--pockets")
    assert code == cli.EXIT_OK, err
    assert "there is no riser" in _lines(out)["pockets"]
    assert "pockets after" not in out  # none is known before that either


def test_a_run_that_ends_before_only_the_riser_is_solid_knows_all_pockets(bench: Bench) -> None:
    trimesh.creation.box(bounds=((0, 0, EDGE_MM), (40, 40, 140))).export(bench.folder / "tall.stl")
    for end_s, casting_is_open in ((3.0, True), (8.552, False)):
        early = INPUTS.replace("end_time_s = 1000.0", f"end_time_s = {end_s}")
        bench.write(early + _riser("tall"))
        code, out, err = bench.solidify("--no-file", "--yes", "--pockets")
        assert code == cli.EXIT_OK, err
        lines = _lines(out)
        assert lines["result"].startswith("INCOMPLETE")
        assert ("not solid at the end" in lines["casting"]) is casting_is_open
        assert ("pockets after" in out) is casting_is_open


def test_half_a_casting_has_half_the_pocket_and_says_so(bench: Bench) -> None:
    small = {"whole": ((10, 10, 40), (30, 30, 55)), "half": ((10, 10, 40), (20, 30, 55))}
    for name, bounds in small.items():
        trimesh.creation.box(bounds=bounds).export(bench.folder / f"{name}.stl")
    bench.write(INPUTS + _riser("whole"))
    whole = bench.solidify("--no-file", "--yes", "--pockets")[1]
    assert "cut model" not in whole
    trimesh.creation.box(bounds=((0, 0, 0), (20, 40, 40))).export(bench.folder / "cast.stl")
    code, _, err = bench.main(
        "import", bench.folder / "cast.stl", "-o", bench.project, "--unit", "mm", "--force"
    )
    assert code == cli.EXIT_OK, err
    sides = "sand_thickness_m = [[0.02, 0], [0.02, 0.02], [0.02, 0.02]]"
    bench.write(
        f'alloy_id = "{fake.ALLOY}"\n'
        + INPUTS.replace("sand_thickness_m = 0.02", sides)
        + _riser("half")
        + '[outer.sides.x_max]\nkind = "symmetry_plane"\n'
    )
    code, half, err = bench.solidify("--no-file", "--yes", "--pockets")
    assert code == cli.EXIT_OK, err

    def pocket(out: str) -> tuple[str, ...]:
        found = re.search(r"pocket 1: at ([\d.]+) s, .*, ([\d.]+) cm3 not solid \(([\d.]+) %", out)
        assert found is not None
        return found.groups()

    assert pocket(half)[::2] == pocket(whole)[::2]  # the time and the share
    assert 2 * float(pocket(half)[1]) == pytest.approx(float(pocket(whole)[1]), rel=1e-3)
    assert _lines(half)["pockets of a cut model"].startswith("the volumes are those of the simulat")


def test_pockets_that_cannot_be_found_do_not_cost_the_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(self: LiquidRegions) -> None:
        raise RuntimeError("fictitious")

    monkeypatch.setattr(LiquidRegions, "finish", fail)
    bench.write(INPUTS + RISER)
    code, out, err = bench.solidify("-o", bench.results, "--yes", "--pockets")
    assert code == cli.EXIT_OK, err
    assert _lines(out)["pockets"] == "not known, see the warnings"
    assert "liquid_regions" in err
    assert bench.results.exists()


def test_an_error_in_the_list_of_pockets_does_not_cost_the_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> None:
        raise RuntimeError("fictitious")

    monkeypatch.setattr("mrfoundry.workflow.cut_off_pockets", fail)
    bench.write(INPUTS + RISER)
    code, out, err = bench.solidify("-o", bench.results, "--yes", "--pockets")
    assert code == cli.EXIT_OK, err
    lines = _lines(out)
    assert lines["pockets"] == "not known, because of an unexpected RuntimeError: fictitious"
    assert "all metal solid after" in lines
    assert bench.results.exists()


def test_the_lines_of_the_pockets(bench: Bench) -> None:
    domain = _direct(bench).result.domain
    causes = [cause for cause in IsolationCause if cause is not IsolationCause.INHERITED]
    found = CutOffPockets(True, tuple(_pocket(cause) for cause in causes), 2, 9.0)
    lines = cli_solidify.pocket_lines(found, domain)
    where = "near x 12.5, y 17.5, z 22.5 mm, 5 cm3 not solid (7.8 % of the casting)"
    assert lines == [
        "pockets: 4 cut off from every riser while not solid; places to look at, not a verdict",
        f"pocket 1: at 2.5 s, {where}, not connected to a riser from the start",
        f"pocket 2: at 2.5 s, {where}, the metal between it and the riser was solid",
        f"pocket 3: at 2.5 s, {where}, the riser it was connected to was solid first",
        f"pocket 4: at 2.5 s, {where}, it was solid and melted again",
        "pockets too small for this grid: 2 of fewer than 27 voxels, not listed; a smaller voxel "
        "can show whether they are real",
    ]
    start = _pocket(IsolationCause.NO_RISER, time_s=0.0, connected_again_s=90.0)
    [_, line] = cli_solidify.pocket_lines(CutOffPockets(True, (start,), 0, 99.0), domain)
    assert line.startswith("pocket 1: from the start, near x")
    assert line.endswith(", it or a part of it was connected with a riser again at 90 s (1.5 min)")
    [none] = cli_solidify.pocket_lines(CutOffPockets(True, (), 0, 9.0), domain)
    assert none == (
        "pockets: none was found that was cut off from every riser while not solid; this does not "
        "mean that the casting is fed: a riser can run empty while it is still connected"
    )


def test_an_empty_list_says_that_a_riser_can_run_empty(bench: Bench) -> None:
    # A riser of 25 cm3 on a plate of 450 cm3. With a fictitious shrinkage of 5.5 % the two need
    # 0.055 * 475 = 26.1 cm3, more than it holds. Neither the times nor the pockets show it.
    for name, bounds in {
        "plate": ((0, 0, 0), (150, 150, 20)),
        "flat": ((50, 50, 20), (100, 100, 30)),
    }.items():
        trimesh.creation.box(bounds=bounds).export(bench.folder / f"{name}.stl")
    bench.project.unlink()
    for command in (
        ("import", bench.folder / "plate.stl", "-o", bench.project, "--unit", "mm"),
        ("set-mold", bench.project, "--top", "+z"),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        assert bench.main(*command)[0] == cli.EXIT_OK
    bench.write(
        "mold_above_open_top_m = 0.0\n"
        + INPUTS
        + _riser("flat")
        + 'open_top = true\n[outer.open_metal]\nkind = "adiabatic"\n'
    )
    code, out, err = bench.solidify("--no-file", "--yes", "--pockets")
    assert code == cli.EXIT_OK, err
    lines = _lines(out)
    assert lines["last place to freeze"].endswith("in the riser")
    assert lines["pockets"].startswith("none was found")
    assert lines["pockets"].endswith("a riser can run empty while it is still connected")


def test_of_many_pockets_the_largest_are_printed_and_the_others_counted(bench: Bench) -> None:
    domain = _direct(bench).result.domain
    many = CutOffPockets(True, (_pocket(IsolationCause.CUT_OFF),) * 13, 0, 9.0)
    lines = cli_solidify.pocket_lines(many, domain)
    assert lines[0].startswith("pockets: 13 cut off")
    assert len(lines) == 12
    assert lines[-1] == "smaller pockets not shown: 3"


def test_ctrl_c_prints_the_pockets_so_far(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli_solidify._ProgressLine, "show", lambda self, row: signal.raise_signal(signal.SIGINT)
    )
    bench.write(INPUTS + RISER)
    code, out, _ = bench.solidify("--no-file", "--yes", "--pockets")
    assert code == cli.EXIT_INTERRUPTED
    assert "pockets: none was found" in out
    [end] = [line for line in out.splitlines() if line.startswith("pockets after ")]
    assert end.endswith(" are not known: the casting was not solid at the end of the run")


# --- Ctrl-C -------------------------------------------------------------------------------


def test_ctrl_c_keeps_the_result_so_far_and_ends_as_interrupted(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = signal.getsignal(signal.SIGINT)
    monkeypatch.setattr(
        cli_solidify._ProgressLine, "show", lambda self, row: signal.raise_signal(signal.SIGINT)
    )
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == 130
    assert err.splitlines()[-1] == "error: interrupted"
    assert _lines(out)["result"] == "INCOMPLETE, stopped by Ctrl-C before all metal was solid"
    assert _lines(out)["stopped by Ctrl-C at"].endswith(" s")
    assert out.endswith(f"wrote {bench.results}\n")
    stored = load_solidification_result(bench.results)
    assert stored.stopped_by_caller
    assert 0.0 < stored.end_time_s < 1.0
    assert signal.getsignal(signal.SIGINT) is before


def test_an_ignored_ctrl_c_stays_ignored(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # as in a background job of a shell
    monkeypatch.setattr(
        cli_solidify._ProgressLine, "show", lambda self, row: signal.raise_signal(signal.SIGINT)
    )
    code, out, err = bench.solidify("--no-file", "--yes")
    assert code == cli.EXIT_OK, err
    assert "result: all metal is solid" in out
    assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN


def test_a_second_ctrl_c_ends_without_a_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def twice(self: object, row: object) -> None:
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr(cli_solidify._ProgressLine, "show", twice)
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == 130
    assert err.splitlines()[-1] == "error: interrupted"
    assert "all metal solid after" not in out
    assert not bench.results.exists()


@posix_only
def test_a_real_terminal_shows_the_question_the_progress_and_stops_on_ctrl_c(bench: Bench) -> None:
    if sys.platform == "win32":  # skipped there; mypy must not look for os functions it lacks
        return
    bench.write("stop_when_solid = false\n" + INPUTS.replace("= 1000.0\n", "= 100000.0\n", 1))
    ours, theirs = os.openpty()
    process: subprocess.Popen[bytes] | None = None
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "mrfoundry.app.cli", *bench.argv("-o", bench.results)],
            stdin=theirs,
            stdout=subprocess.PIPE,
            stderr=theirs,
            start_new_session=True,
        )
        os.close(theirs)
        shown = _read_until(ours, b"start the run? [y/N] ")
        os.write(ours, b"y\n")
        shown += _read_until(ours, b"(Ctrl-C stops)")
        process.send_signal(signal.SIGINT)
        shown += _read_until(ours, b"error: interrupted")
        assert process.stdout is not None
        out = process.stdout.read().decode()
        code = process.wait(PROCESS_TIMEOUT_S)
    finally:
        if process is not None and process.poll() is None:
            process.kill()  # a failed or interrupted test must not leave the run behind
            process.wait()
        os.close(ours)
    assert code == -signal.SIGINT
    assert b"generating the voxel grid..." in shown
    assert b"\r" in shown
    assert "stopped by Ctrl-C at: " in out
    assert load_solidification_result(bench.results).stopped_by_caller


def _read_until(terminal: int, text: bytes) -> bytes:
    found = b""
    deadline = time.monotonic() + PROCESS_TIMEOUT_S
    while text not in found:
        assert time.monotonic() < deadline, found
        found += os.read(terminal, 4096)
    return found


def _read_to_end(terminal: int) -> bytes:
    """What the program still writes to the terminal until it ends."""
    found = b""
    # At the end Linux raises an error and macOS gives nothing.
    with contextlib.suppress(OSError):
        while more := os.read(terminal, 4096):
            found += more
    return found


def test_an_adiabatic_open_top_needs_no_other_value(bench: Bench) -> None:
    bench.write(
        "mold_above_open_top_m = 0\n"
        + INPUTS
        + RISER
        + 'open_top = true\n[outer.open_metal]\nkind = "adiabatic"\n'
    )
    code, _, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    _assert_same_fields(
        bench,
        _direct(
            bench,
            bodies=(_mesh_body(bench, "riser 1", BodyRole.RISER, open_top=True),),
            outer=OuterConditions(open_metal=Adiabatic()),
            mold_above_open_top_m=0.0,
        ),
    )


def test_a_ctrl_c_during_the_save_keeps_the_finished_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(run: SolidificationRun, path: Path) -> None:
        signal.raise_signal(signal.SIGINT)
        save_solidification_run(run, path)

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", interrupted)
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == 130
    assert _lines(out)["result"] == "all metal is solid"
    assert err.splitlines()[-1] == "error: interrupted"
    load_solidification_result(bench.results)


# --- places the file cannot go to ---------------------------------------------------------


@posix_only
@pytest.mark.parametrize("kind", ["fifo", "dangling link", "link to a fifo"])
def test_a_place_that_cannot_hold_the_file_is_refused_before_the_run(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if sys.platform == "win32":  # skipped there; mypy must not look for os functions it lacks
        return
    fifo = bench.folder / "fifo"
    os.mkfifo(fifo)
    place = {"fifo": fifo}.get(kind, bench.folder / "link.h5")
    if kind != "fifo":
        place.symlink_to(fifo if "fifo" in kind else bench.folder / "none" / "r.h5")
    monkeypatch.setattr(cli_solidify, "_prepare", lambda *args: pytest.fail("too late"))
    message = bench.error("-o", place, "--yes", "--force")
    assert ("not a regular file" if "fifo" in kind else "cannot be written") in message
    assert fifo.is_fifo()


@posix_only
@pytest.mark.parametrize("force", [(), ("--force",)], ids=["without force", "force"])
@pytest.mark.parametrize(
    "links",
    [
        {"r.h5": "r.h5"},
        {"r.h5": "back.h5", "back.h5": "r.h5"},
        {"r.h5": "loop.h5", "loop.h5": "loop.h5"},
    ],
    ids=["to itself", "of two links", "behind a link"],
)
def test_a_link_that_loops_is_refused_before_the_run(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, links: dict[str, str], force: tuple[str, ...]
) -> None:
    for name, target in links.items():
        (bench.folder / name).symlink_to(target)
    before = sorted(bench.folder.iterdir())
    monkeypatch.setattr(cli_solidify, "_prepare", lambda *args: pytest.fail("too late"))
    message = bench.error("-o", bench.results, "--yes", *force)
    assert f"cannot be written to {bench.results}: its symbolic links form a loop" in message
    assert sorted(bench.folder.iterdir()) == before


def test_the_profile_is_never_overwritten(bench: Bench) -> None:
    material = bench.profile / "materials" / f"{fake.SAND}.toml"
    before = material.read_bytes()
    message = bench.error("-o", material, "--yes", "--force")
    assert "cannot be in the folder of --profile" in message
    assert material.read_bytes() == before


def test_a_result_too_large_for_the_file_is_refused_before_the_run(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mrfoundry.solid.DEFAULT_MAX_RESULTS_BYTES", 100_000)
    message = bench.error("-o", bench.results, "--yes")
    # 4096 cells with two states of 16 bytes and 17 bytes besides them.
    assert "would need up to 0.200704 MB, more than the largest results file, 0.1 MB" in message


def test_the_size_named_before_the_run_covers_the_fields_of_the_file(bench: Bench) -> None:
    bench.write("output_times_s = [1, 2]\n" + INPUTS)
    assert bench.solidify("-o", bench.results, "--yes")[0] == cli.EXIT_OK
    result = load_solidification_result(bench.results)
    assert len(result.outputs) <= 2 + cli_solidify._STATES_WITHOUT_OUTPUT_TIMES


def test_a_file_made_during_the_run_is_kept(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli_solidify._ProgressLine, "show", lambda self, row: bench.results.write_text("theirs")
    )
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK
    assert bench.results.read_text() == "theirs"
    other = bench.folder / "r-2.h5"
    load_solidification_result(other)
    assert out.endswith(f"wrote {other}\n")
    assert f"note: {bench.results} was made by another program during the run" in err


def test_a_file_made_during_the_save_is_kept(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(run: SolidificationRun, path: Path) -> None:
        save_solidification_run(run, path)
        bench.results.write_text("theirs")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", slow)
    assert bench.solidify("-o", bench.results, "--yes")[0] == cli.EXIT_OK
    assert bench.results.read_text() == "theirs"
    load_solidification_result(bench.folder / "r-2.h5")


@pytest.mark.parametrize("taken", [False, True])
def test_a_disk_without_hard_links_works(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, taken: bool
) -> None:
    def no_links(run: SolidificationRun, path: Path) -> None:
        save_solidification_run(run, path)
        if taken:
            bench.results.write_text("theirs")

    def link(source: object, target: object) -> None:
        raise PermissionError("no hard links here")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", no_links)
    monkeypatch.setattr(os, "link", link)
    assert bench.solidify("-o", bench.results, "--yes")[0] == cli.EXIT_OK
    load_solidification_result(bench.folder / ("r-2.h5" if taken else "r.h5"))
    assert not list(bench.folder.glob(".mrf-*"))


@posix_only
@pytest.mark.parametrize("case", ["link", "long name", "long suffix"])
def test_the_numbered_file_can_always_be_made(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """The name of a link can be on another disk than its file; a long name has no room."""
    place, output = bench.results, bench.results
    expected = bench.folder / "r-2.h5"
    if case == "link":
        (bench.folder / "elsewhere").mkdir()
        output = bench.folder / "elsewhere" / "link.h5"
        output.symlink_to(place)
    elif case == "long suffix":
        place = output = bench.folder / ("a." + "b" * 253)
        expected = bench.folder / ("a-2." + "b" * 251)
    else:
        place = output = bench.folder / ("n" * 252 + ".h5")
        expected = bench.folder / ("n" * 250 + "-2.h5")

    def slow(run: SolidificationRun, path: Path) -> None:
        save_solidification_run(run, path)
        place.write_text("theirs")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", slow)
    code, out, _ = bench.solidify("-o", output, "--yes")
    assert code == cli.EXIT_OK
    assert out.endswith(f"wrote {expected}\n")
    load_solidification_result(expected)
    assert place.read_text() == "theirs"


def test_ctrl_c_right_after_the_link_leaves_nothing_behind(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(run: SolidificationRun, path: Path) -> None:
        signal.raise_signal(signal.SIGINT)
        save_solidification_run(run, path)

    link = os.link

    def link_then_ctrl_c(source: Path, target: Path) -> None:
        link(source, target)
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", interrupted)
    monkeypatch.setattr(os, "link", link_then_ctrl_c)
    code, out, _ = bench.solidify("-o", bench.results, "--yes")
    assert code == 130
    assert out.endswith(f"wrote {bench.results}\n")
    assert not list(bench.folder.glob(".mrf-*"))


@posix_only
def test_a_failed_save_names_the_file_of_the_user(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(run: object, path: Path) -> None:
        raise OSError(27, "File too large", str(path))

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", full)
    _, _, err = bench.solidify("-o", bench.results, "--yes")
    last = err.splitlines()[-1]
    assert last == f"error: the results file {bench.results} was not written: File too large"


@posix_only
def test_a_link_to_a_new_file_stays_a_link(bench: Bench) -> None:
    link = bench.folder / "link.h5"
    link.symlink_to(bench.results)
    code, out, _ = bench.solidify("-o", link, "--yes")
    assert code == cli.EXIT_OK
    assert out.endswith(f"wrote {link}\n")
    assert link.is_symlink()
    load_solidification_result(bench.results)


@posix_only
def test_the_file_has_the_usual_permissions_with_and_without_force(bench: Bench) -> None:
    # The file is written in a private folder, but others may have to read it.
    before = os.umask(0o027)
    try:
        for force in ((), ("--force",)):
            bench.results.unlink(missing_ok=True)
            assert bench.solidify("-o", bench.results, "--yes", *force)[0] == cli.EXIT_OK
            assert stat.S_IMODE(bench.results.stat().st_mode) == 0o640, force
    finally:
        os.umask(before)


def test_a_second_ctrl_c_during_the_save_costs_the_file_only(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(run: SolidificationRun, path: Path) -> None:
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", interrupted)
    code, out, _ = bench.solidify("-o", bench.results, "--yes")
    assert code == 130
    assert _lines(out)["result"] == "all metal is solid"
    assert "wrote" not in out
    assert not bench.results.exists()
    assert not list(bench.folder.glob(".mrf-*"))


def test_a_folder_that_stays_behind_does_not_hide_the_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    rmdir = os.rmdir

    def in_use(path: str | Path, **kwargs: int | None) -> None:  # by a virus scanner, for example
        if ".mrf-" in str(path):
            raise PermissionError("in use")
        rmdir(path, **kwargs)

    monkeypatch.setattr(os, "rmdir", in_use)
    code, out, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK, err
    assert out.endswith(f"wrote {bench.results}\n")
    load_solidification_result(bench.results)


@posix_only
def test_a_folder_whose_path_is_too_long_for_the_save_is_refused_before_the_run(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform == "win32":  # skipped there; mypy must not look for os functions it lacks
        return
    longest = os.pathconf(bench.folder, "PC_PATH_MAX") - 1  # its zero at the end counts
    folder = bench.folder
    while len(str(folder)) < longest - 20:  # room for r.h5, not for a file of the save
        folder /= "d" * min(200, longest - 21 - len(str(folder)))
    folder.mkdir(parents=True)
    monkeypatch.setattr(cli_solidify, "_prepare", lambda *args: pytest.fail("too late"))
    message = bench.error("-o", folder / "r.h5", "--yes")
    assert "cannot be written" in message
    assert "too long" in message


def test_the_longest_work_file_is_that_of_the_save(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    names: list[str] = []
    replace = os.replace

    def noted(source: str | Path, target: str | Path) -> None:
        names.append(Path(source).name)
        replace(source, target)

    monkeypatch.setattr(os, "replace", noted)
    assert bench.solidify("-o", bench.results, "--yes")[0] == cli.EXIT_OK
    assert [len(name) for name in names] == [len(cli_solidify._LONGEST_WORK_FILE)]


def test_a_failure_without_a_text_is_named(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(run: object, path: Path) -> None:
        raise MemoryError

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", full)
    _, _, err = bench.solidify("-o", bench.results, "--yes")
    assert err.splitlines()[-1].endswith("was not written: MemoryError")


@posix_only
def test_a_link_made_during_the_save_is_kept_without_hard_links(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(run: SolidificationRun, path: Path) -> None:
        save_solidification_run(run, path)
        bench.results.symlink_to(bench.folder / "nowhere")

    def link(source: object, target: object) -> None:
        raise PermissionError("no hard links here")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", slow)
    monkeypatch.setattr(os, "link", link)
    assert bench.solidify("-o", bench.results, "--yes")[0] == cli.EXIT_OK
    assert bench.results.is_symlink()
    load_solidification_result(bench.folder / "r-2.h5")


def test_the_curves_of_thermocouples_count_in_the_size(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    points = "".join(
        f'[[thermocouples]]\nname = "p{i}"\nposition_m = [0.02, 0.02, 0.02]\n' for i in range(9)
    )
    bench.write(INPUTS.replace("end_time_s = 1000", "end_time_s = 100") + points)
    # 4801 steps of 0.02083 s with 10 values of 8 bytes, besides 200704 bytes for the fields.
    monkeypatch.setattr("mrfoundry.solid.DEFAULT_MAX_RESULTS_BYTES", 500_000)
    assert "the largest results file, 0.5 MB" in bench.error("-o", bench.results, "--yes")


# --- a stdout without a reader ------------------------------------------------------------


def _process(
    bench: Bench, *args: str | Path, shell: str, stdout: int = subprocess.PIPE
) -> subprocess.CompletedProcess[str]:
    """``mrf solidify`` in a shell; ``shell`` follows the command."""
    command = [sys.executable, "-m", "mrfoundry.app.cli", *bench.argv(*args)]
    return subprocess.run(
        ["bash", "-c", f'"$@" {shell}', "bash", *command],
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        timeout=PROCESS_TIMEOUT_S,
        check=False,
    )


@posix_only
@pytest.mark.parametrize("shell", ["", ">&-"], ids=["no reader", "closed"])
def test_the_results_file_is_written_without_a_stdout(bench: Bench, shell: str) -> None:
    # The reader is gone before the command starts; that of ``| true`` ends at any time.
    reader, writer = os.pipe()
    os.close(reader)
    try:
        done = _process(bench, "-o", bench.results, "--yes", shell=shell, stdout=writer)
    finally:
        os.close(writer)
    assert done.returncode == 0, done.stderr
    assert "error: " not in done.stderr
    # What stdout could not take is on stderr.
    assert "result: all metal is solid" in done.stderr
    assert f"wrote {bench.results}" in done.stderr
    assert "the grid is coarse for the heat" in done.stderr
    load_solidification_result(bench.results)


class _Gone(io.StringIO):
    """A stdout whose reader goes away after the lines before the run."""

    def write(self, text: str) -> int:
        if text.startswith("result: "):
            raise BrokenPipeError
        return super().write(text)


def test_a_failed_save_is_reported_without_a_reader(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(result: object, path: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", full)
    monkeypatch.setattr(sys, "stdout", _Gone())
    code, _, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_ERROR
    assert (
        err.splitlines()[-1]
        == f"error: the results file {bench.results} was not written: disk full"
    )


@posix_only
def test_without_a_file_the_result_is_not_lost_either(bench: Bench) -> None:
    done = _process(bench, "--no-file", "--yes", shell=">&-")
    assert "note: stdout cannot be written; the result follows here" in done.stderr
    assert "all metal solid after: " in done.stderr


@posix_only
def test_without_a_file_the_result_is_not_lost_when_the_reader_leaves(bench: Bench) -> None:
    """As in ``mrf solidify ... | head -3``; the question holds the run until the reader is gone."""
    if sys.platform == "win32":  # skipped there; mypy must not look for os functions it lacks
        return
    ours, theirs = os.openpty()
    process: subprocess.Popen[bytes] | None = None
    limit: threading.Timer | None = None
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "mrfoundry.app.cli", *bench.argv("--no-file")],
            stdin=theirs,
            stdout=subprocess.PIPE,
            stderr=theirs,
            start_new_session=True,
        )
        limit = threading.Timer(PROCESS_TIMEOUT_S, process.kill)  # ends every read below
        limit.start()
        os.close(theirs)
        _read_until(ours, b"start the run? [y/N] ")
        assert process.stdout is not None
        read = [process.stdout.readline() for _ in range(3)]
        process.stdout.close()
        os.write(ours, b"y\n")
        shown = _read_to_end(ours).decode()
        code = process.wait(PROCESS_TIMEOUT_S)
    finally:
        if limit is not None:
            limit.cancel()
        if process is not None and process.poll() is None:
            process.kill()  # a failed or interrupted test must not leave the run behind
            process.wait()
        os.close(ours)
    assert code == cli.EXIT_OK, shown
    assert all(read)  # stdout had a reader before the run
    assert "note: stdout cannot be written; the result follows here" in shown
    assert "all metal solid after: " in shown


class _BrokenFromResult(_Gone):
    """Both streams in one pipe, as in ``2>&1 | tee``, whose reader a Ctrl-C ended."""

    def write(self, text: str) -> int:
        if text.startswith("note: stdout"):
            raise BrokenPipeError
        return super().write(text)


def test_the_file_is_written_without_any_reader(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdout", _Gone())
    monkeypatch.setattr(sys, "stderr", _BrokenFromResult())
    assert cli.main(bench.argv("-o", bench.results, "--yes")) == cli.EXIT_ERROR
    load_solidification_result(bench.results)


def test_ctrl_c_without_any_reader_still_ends_as_ctrl_c(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(run: SolidificationRun, path: Path) -> None:
        signal.raise_signal(signal.SIGINT)
        save_solidification_run(run, path)

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", interrupted)
    monkeypatch.setattr(sys, "stdout", _Gone())
    monkeypatch.setattr(sys, "stderr", _BrokenFromResult())
    assert cli.main(bench.argv("-o", bench.results, "--yes")) == 130
    load_solidification_result(bench.results)


def test_an_unknown_mold_type_is_an_ordinary_error(bench: Bench) -> None:
    bench.profile = fake.write_profile(bench.folder / "with_temperatures", temperatures=True)
    lines = [line for line in INPUTS.splitlines() if "temperature_k" not in line]
    bench.write("\n".join(['mold_type = "fake_mold"', *lines]))
    message = bench.error("--no-file", "--yes")
    assert message.startswith(f"solidification run with {bench.inputs}: ")
    assert "fake_mold" in message


def test_the_progress_line_fits_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    for columns in (80, 30):
        err = Terminal()
        line = cli_solidify._ProgressLine(err)
        monkeypatch.setattr(cli_solidify._ProgressLine, "_columns", lambda self, n=columns: n)
        line.show(RunProgress(1234.5678, 98765.4, 10, 20, 0.12345, 123456.7))
        line.show(RunProgress(2.0, 98765.4, 10, 20, 0.5, 1.0))
        first, second = err.getvalue().split("\r")[1:]
        assert len(first) == len(second) < columns  # the second covers the first
        assert first.startswith("12.3 % solid at 1235 s, at mo")


# --- the documentation --------------------------------------------------------------------

DOCS = Path(__file__).resolve().parents[3] / "docs"


def _section() -> str:
    text = (DOCS / "cli.md").read_text("utf-8").split("### `mrf solidify`\n")[1]
    return text.split("\n### ")[0]


def test_docs_show_the_help_of_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["solidify", "--help"])
    assert f"$ mrf solidify --help\n{capsys.readouterr().out}```" in _section()


def test_the_docs_example_prints_what_the_command_prints(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section()
    assert "**Every value in this example is fictitious**" in section
    monkeypatch.chdir(bench.folder)
    toml = section.split("```toml\n")[1].split("```")[0]
    Path("solidify.toml").write_text(toml, "utf-8")
    example = section.split("```text\n$ mrf ")[2].split("```")[0]
    command, expected = example.split("\n", 1)
    code, out, err = bench.main(*command.split())
    assert code == cli.EXIT_OK, err

    def without_machine(text: str) -> list[str]:
        """The duration depends on the computer."""
        return [line for line in text.splitlines() if not line.startswith("estimate duration: ")]

    # A terminal mixes the two streams; the docs show the lines as they come.
    errors = [line for line in expected.splitlines() if line.startswith("warning: ")]
    others = [line for line in without_machine(expected) if line not in errors]
    assert err.splitlines() == errors
    assert without_machine(out) == others


def test_the_template_of_the_user_page_has_only_keys_of_the_file(bench: Bench) -> None:
    page = (DOCS / "user" / "solidification.md").read_text("utf-8")
    template = page.split("```toml\n")[1].split("```")[0]
    bench.write(template)
    assert str(bench.inputs) in bench.error("--no-file", "--yes")  # nothing runs with "..."
    values = {
        "end_time_s = ...": "end_time_s = 1000.0",
        'sand_material = "..."': f'sand_material = "{fake.SAND}"',
        "pour_temperature_k = { value = ...": "pour_temperature_k = { value = 1000.0",
        "mold_temperature_k = { value = ...": "mold_temperature_k = { value = 300.0",
        'source_keys = ["..."]': 'source_keys = ["Fake2000"]',
        "sand_thickness_m = ...": "sand_thickness_m = 0.02",
    }
    for old, new in values.items():
        assert old in template
        template = template.replace(old, new)
    bench.write(template)
    code, _, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_OK, err


def test_the_template_with_all_keys_has_every_key_of_the_file(tmp_path: Path) -> None:
    page = (DOCS / "user" / "solidification.md").read_text("utf-8")
    template = page.split("## All keys\n")[1].split("```toml\n")[1].split("```")[0]
    assert not re.search(r"= *[0-9]", template)  # no made-up number to copy
    text = re.sub(r"^#", "", template, flags=re.MULTILINE)
    booleans = ("stop_when_solid", "open_casting_top", "open_top")
    text = re.sub(rf"^({'|'.join(booleans)}) = \.\.\.", r"\1 = true", text, flags=re.MULTILINE)
    text = text.replace('role = "..."', 'role = "riser"').replace('unit = "..."', 'unit = "mm"')
    text = text.replace("[..., ...] ", "[1, 2] ").replace('"..."', '"Fake2000"')
    # Only one of the two is allowed.
    text = re.sub(r"^time_step_s.*$", "", text, flags=re.MULTILINE).replace("...", "0.5")
    path = tmp_path / "all.toml"
    path.write_text(text.replace("end_time_s = 0.5", "end_time_s = 9"), "utf-8")
    given = read_solidification_input_file(path)
    assert given.bodies[0].open_top
    assert given.outer is not None
    for key in _ROOT_KEYS:
        heading = rf"\[+{key}[\].]"
        assert re.search(rf"^#?{key} = |^#{heading}", template, re.MULTILINE), key
