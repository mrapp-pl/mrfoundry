"""The material files of ``docs/foundry-profile.md`` pass the checker and run in ``mrf solidify``.

The tests write the files that the page shows into a folder, as a reader would. The page says that
every value is made up; the values written here are, too.
"""

import re
from pathlib import Path

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.core.materials import PROPERTY_CATALOG, PropertyForm

DOCS = Path(__file__).resolve().parents[3] / "docs"
# partition, not split: without the heading the tests fail, and the file can still be collected.
SECTION = (DOCS / "foundry-profile.md").read_text("utf-8").partition("\n## Material files\n")[2]
SECTION = SECTION.split("\n## ")[0]
USER_PAGE = (DOCS / "user" / "solidification.md").read_text("utf-8")
FILES = {
    name: text
    for text, name in re.findall(
        r"^```(?:toml|bibtex)\n([#%] (\S+)\n.*?)^```$", SECTION, re.DOTALL | re.MULTILINE
    )
}
ALLOY = "materials/example_alloy.toml"
SAND = "materials/example_sand.toml"
CONTACT = "materials/example_alloy_on_sand.toml"
ENTRY = re.compile(r"\[\[(?:properties|tables)\]\]\nproperty = \"(\w+)\"\n(?:.+\n)+")
OUTER_WARNING = "the outer mold cells warmed by up to"

INPUTS = """
end_time_s = 1000.0
sand_material = "example_sand"
pour_temperature_k = { value = 1100.0, source_keys = ["Fictitious2000"] }
mold_temperature_k = { value = 300.0, source_keys = ["Fictitious2000"] }
sand_thickness_m = 0.02
spacing_m = 0.005
"""
RISER = """
[[bodies]]
name = "riser 1"
role = "riser"
file = "riser.stl"
unit = "mm"
open_top = true
"""


class Bench:
    """A folder with a project, the profile of the page and an input file."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.folder = folder
        self.profile = folder / "profile"
        self._capsys = capsys
        (self.profile / "materials").mkdir(parents=True)
        for name, text in FILES.items():
            self.write(name, text)
        cube = trimesh.creation.box(bounds=((0, 0, 0), (40, 40, 40)))
        cube.export(folder / "cube.stl")
        trimesh.creation.box(bounds=((10, 10, 40), (30, 30, 60))).export(folder / "riser.stl")
        project = folder / "cube.mrcast"
        self.ok("import", folder / "cube.stl", "-o", project, "--unit", "mm")
        self.ok("set-alloy", project, "--alloy", "example_alloy", "--profile", self.profile)
        self.ok("set-mold", project, "--top", "+z")

    def write(self, name: str, text: str) -> None:
        (self.profile / name).write_text(text, "utf-8")

    def main(self, *args: str | Path) -> tuple[int, str, str]:
        self._capsys.readouterr()
        code = cli.main([str(arg) for arg in args])
        captured = self._capsys.readouterr()
        return code, captured.out, captured.err

    def ok(self, *args: str | Path) -> tuple[str, str]:
        code, out, err = self.main(*args)
        assert code == cli.EXIT_OK, err
        return out, err

    def solidify(self, *args: str, inputs: str = INPUTS) -> tuple[int, str, str]:
        path = self.folder / "in.toml"
        path.write_text(inputs, "utf-8")
        project = self.folder / "cube.mrcast"
        return self.main(
            "solidify", project, "--inputs", path, "--profile", self.profile, "--yes", *args
        )

    def run(self, inputs: str = INPUTS) -> tuple[str, str]:
        """The line with the freezing time, and the warnings, of a run that ends well."""
        code, out, err = self.solidify("--no-file", inputs=inputs)
        assert code == cli.EXIT_OK, err
        assert "result: all metal is solid" in out
        return next(line for line in out.splitlines() if line.startswith("all metal solid")), err


@pytest.fixture
def bench(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Bench:
    assert set(FILES) == {"profile.toml", "refs.bib", ALLOY, SAND, CONTACT}
    return Bench(tmp_path, capsys)


def _enthalpy_alloy() -> str:
    """The alloy of the page, described by the enthalpy table of the page instead."""
    text = ENTRY.sub(
        lambda entry: (
            ""
            if entry[1] in ("latent_heat_j_per_kg", "solid_fraction", "specific_heat_j_per_kg_k")
            else entry[0]
        ),
        FILES[ALLOY],
    )
    old = 'thermal_model = "cp_latent"\n'
    assert old in text
    assert "`reference_temperature_k = 300.0`" in SECTION
    text = text.replace(old, 'thermal_model = "enthalpy"\nreference_temperature_k = 300.0\n')
    table = SECTION.split('```toml\n[[tables]]\nproperty = "enthalpy_j_per_kg"\n')[1]
    return f'{text}\n[[tables]]\nproperty = "enthalpy_j_per_kg"\n{table.split("```")[0]}'


def test_the_example_profile_passes_the_check_with_the_draft_warning_only(bench: Bench) -> None:
    _, err = bench.ok("profile", "check", bench.profile)
    warnings = err.splitlines()
    assert len(warnings) == 1, err
    assert "draft" in warnings[0]


def test_the_example_alloy_with_a_freezing_range_runs(bench: Bench) -> None:
    _, err = bench.run()
    assert "example_alloy." not in err  # liquidus and solidus agree with the solid fraction
    assert "freezes at one temperature" not in err


def test_the_enthalpy_table_describes_the_same_alloy(bench: Bench) -> None:
    by_solid_fraction, _ = bench.run()
    bench.write(ALLOY, _enthalpy_alloy())
    by_enthalpy, _ = bench.run()
    assert by_enthalpy == by_solid_fraction


def _needed() -> list[tuple[str, str]]:
    """Every entry of the example that the page calls needed, with its file."""
    optional = ("liquidus_temperature_k", "solidus_temperature_k")
    return [
        (name, entry[1])
        for name in (ALLOY, SAND, CONTACT)
        for entry in ENTRY.finditer(FILES[name])
        if entry[1] not in optional
    ]


def test_every_needed_entry_of_the_example_is_needed(bench: Bench) -> None:
    needed = _needed()
    assert len(needed) == 9
    for name, prop in needed:
        text = ENTRY.sub(
            lambda entry, prop=prop: "" if entry[1] == prop else entry[0],  # type: ignore[misc]
            FILES[name],
        )
        if name == CONTACT:  # a file without an entry does not load, so the pair has no file
            (bench.profile / name).unlink()
        else:
            bench.write(name, text)
        code, _, err = bench.solidify("--estimate-only")
        assert code == cli.EXIT_ERROR, prop
        assert "inputs are missing" in err
        assert prop in err
        bench.write(name, FILES[name])
    # Without the solid fraction, the liquidus and the solidus are optional.
    text = ENTRY.sub(
        lambda entry: "" if entry[1].endswith("us_temperature_k") else entry[0], FILES[ALLOY]
    )
    bench.write(ALLOY, text)
    assert bench.solidify("--estimate-only")[0] == cli.EXIT_OK


def test_a_solid_fraction_by_volume_needs_the_liquid_density(bench: Bench) -> None:
    by_mass, _ = bench.run()
    old = 'basis = "mass"'
    assert old in FILES[ALLOY]
    text = FILES[ALLOY].replace(old, 'basis = "volume"')
    bench.write(ALLOY, text)
    code, _, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_ERROR
    assert "example_alloy: density_liquid_kg_per_m3" in err
    solid = next(e[0] for e in ENTRY.finditer(text) if e[1] == "density_solid_kg_per_m3")
    bench.write(ALLOY, f"{text}\n{solid.replace('density_solid', 'density_liquid')}")
    assert bench.run()[0] == by_mass  # equal densities: the two fractions are the same


def test_an_enthalpy_table_needs_the_liquidus_and_the_solidus(bench: Bench) -> None:
    text = ENTRY.sub(
        lambda entry: "" if entry[1].endswith("us_temperature_k") else entry[0], _enthalpy_alloy()
    )
    bench.write(ALLOY, text)
    code, _, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_ERROR
    assert "example_alloy: liquidus_temperature_k" in err
    assert "example_alloy: solidus_temperature_k" in err


def test_an_alloy_that_freezes_at_one_temperature_runs_as_the_page_says(bench: Bench) -> None:
    melting = next(
        entry[0] for entry in ENTRY.finditer(FILES[ALLOY]) if entry[1] == "liquidus_temperature_k"
    ).replace("liquidus", "melting")
    text = ENTRY.sub(lambda entry: "" if entry[1] == "solid_fraction" else entry[0], FILES[ALLOY])
    bench.write(ALLOY, f"{text}\n{melting}")
    code, _, err = bench.solidify("--estimate-only")
    assert code == cli.EXIT_ERROR  # the solidus has another value
    assert "differs from melting_temperature_k" in err
    text = ENTRY.sub(lambda entry: "" if entry[1].endswith("us_temperature_k") else entry[0], text)
    bench.write(ALLOY, f"{text}\n{melting}")
    bench.run()


def test_the_table_of_properties_matches_the_catalog() -> None:
    rows = SECTION.split("| Kind | `property` |")[1].split("\n\n")[0].splitlines()[2:]
    needed: dict[str, str] = {}
    for row in rows:
        kinds, props, unit, form, when = (cell.strip() for cell in row.strip("|").split("|"))
        for prop in re.findall(r"`(\w+)`", props):
            spec = PROPERTY_CATALOG[prop]
            needed[prop] = when
            assert f"`{spec.unit}`" == unit, prop
            assert set(re.findall(r"`(\w+)`", kinds)) <= {kind.value for kind in spec.kinds}, prop
            assert form.startswith("table" if spec.form is PropertyForm.TABLE else "value"), prop
            for qualifier in spec.qualifiers:
                assert qualifier in form, prop
    # The conditions are those that the tests above run.
    assert {prop: when.split(",")[0].split(";")[0] for prop, when in needed.items()} == {
        "density_solid_kg_per_m3": "always",
        "thermal_conductivity_w_per_m_k": "always",
        "specific_heat_j_per_kg_k": "always",
        "latent_heat_j_per_kg": "with `cp_latent`",
        "melting_temperature_k": "with `cp_latent`",
        "solid_fraction": "with `cp_latent`",
        "density_liquid_kg_per_m3": 'with a `solid_fraction` whose `basis` is `"volume"`',
        "enthalpy_j_per_kg": "with `enthalpy`",
        "liquidus_temperature_k": "with `enthalpy`",
        "solidus_temperature_k": "with `enthalpy`",
        "moisture_mass_fraction": "optional",
        "heat_transfer_coefficient_w_per_m2_k": ("for every mold material that touches the metal"),
    }


def test_the_blocks_for_a_level_open_top_remove_the_warning(bench: Bench) -> None:
    """The user page: the upper side of a mold that is level with an open top (issue #2873)."""
    step = USER_PAGE.split("## Step 2: write the input file\n")[1].split("\n## ")[0]
    indented = step.split("  ```toml\n")[1].split("  ```")[0]
    blocks = re.sub(r"^  ", "", indented, flags=re.MULTILINE)
    assert not re.search(r"= *[0-9]", blocks)  # no made-up number to copy
    blocks = blocks.replace('source = "..."', 'source = "Fictitious2000"')
    blocks = blocks.replace("coefficient_w_per_m2_k = ...", "coefficient_w_per_m2_k = 20.0")
    blocks = blocks.replace("environment_temperature_k = ...", "environment_temperature_k = 300.0")
    open_metal, upper_side = blocks.split("\n\n")
    assert upper_side.startswith("[outer.sides.z_max]")
    level = INPUTS.replace("sand_thickness_m = 0.02", "sand_thickness_m = 0.06")
    level += f"mold_above_open_top_m = 0\n{RISER}\n"
    _, without = bench.run(level + open_metal + "\n")
    assert OUTER_WARNING in without
    _, thicker = bench.run(level.replace("= 0.06", "= 0.12") + open_metal + "\n")
    assert OUTER_WARNING in thicker  # the larger sand thickness does not help
    _, complete = bench.run(level + blocks)
    assert OUTER_WARNING not in complete
