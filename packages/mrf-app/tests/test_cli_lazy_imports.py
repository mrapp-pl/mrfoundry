"""The ``mrf`` commands without a model do not load trimesh, SciPy or the convergence analysis.

``import mrfoundry.app.cli`` used to load them through the model readers, the workflow and the
analysis modules, so ``mrf --help``, ``mrf profile`` and ``mrf hardware`` paid for libraries
they never use. Each check runs in a fresh interpreter, because the test process has loaded
them already.

The commands that read an STL model do not load OCP, which only the STEP reader needs (#2689).
"""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from mrfoundry.app import cli, cli_hardware, hot_spot_cost, report_export

HEAVY_MODULES = ("trimesh", "scipy", "mrfoundry.analysis.convergence")
SUBPROCESS_TIMEOUT_S = 120

_CHECK = textwrap.dedent(
    """
    import contextlib
    import io
    import sys

    from mrfoundry.app import cli

    with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):
        code = cli.main({argv!r})
    {extra}
    print(",".join(name for name in {heavy!r} if name in sys.modules))
    """
)


def _loaded_heavy_modules(
    argv: list[str], extra: str = "", heavy: tuple[str, ...] = HEAVY_MODULES
) -> list[str]:
    """Run ``cli.main(argv)`` in a fresh interpreter; return those of ``heavy`` it loaded."""
    code = _CHECK.format(argv=argv, extra=extra, heavy=heavy)
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [name for name in result.stdout.strip().split(",") if name]


@pytest.mark.parametrize(
    "argv",
    [
        ["--help"],
        ["--version"],
        ["profile", "--help"],
        ["profile", "show", "--help"],
        ["hardware", "--help"],
        ["analyze", "--help"],
        ["hot-spots", "--help"],
        ["report", "--help"],
        ["solidify", "--help"],
        ["fill", "--help"],
    ],
    ids=" ".join,
)
def test_help_and_version_load_no_model_libraries(argv: list[str]) -> None:
    assert _loaded_heavy_modules(argv) == []


@pytest.mark.parametrize("argv", [["--help"], ["export-step", "--help"]], ids=" ".join)
def test_help_does_not_load_ocp(argv: list[str]) -> None:
    # ``cli_step`` imports ``step_export``, which loads OCP (about a second), in the command.
    assert _loaded_heavy_modules(argv, heavy=("OCP",)) == []


_BLOCK_MM = (120.0, 80.0, 40.0)

# Fictitious numbers, not a recommendation: the command only has to run to its end.
_GATING_INPUTS = """
gate_level_m = 0.0
metal_level_m = 0.17
gating_mass_kg = 1.0
mold_class = "sand"
density_liquid_kg_per_m3 = { value = 7000.0, source_keys = ["FakeLiquid2000"] }
density_solid_kg_per_m3 = { value = 8000.0, source_keys = ["FakeSolid2000"] }
gravity_m_per_s2 = { value = 10.0, source_keys = ["FakeGravity2000"] }

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
effective_head_method = "fill_profile"

[pour_time.manual]
pour_time_s = 4.0

[gating_ratio]
ratio = [1, 2, 2]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = { value = 0.5, source_keys = ["FakeLimit2000"] }
verified = true

[[ingates]]
point_m = [0.0, 0.04, 0.0]
"""


@pytest.fixture(scope="module")
def stl_folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder with an STL block, its analyzed project with a mold, and gating inputs."""
    import trimesh

    folder = tmp_path_factory.mktemp("stl")
    model, project = folder / "block.stl", folder / "block.mrcast"
    block = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), _BLOCK_MM])
    block.export(model, file_type="stl")
    for argv in (
        ["import", str(model), "--unit", "mm", "-o", str(project)],
        ["analyze", str(project), "--spacing-mm", "10"],
        ["set-mold", str(project), "--top", "+z", "--parting-height", "20"],
    ):
        assert cli.main(argv) == cli.EXIT_OK
    (folder / "gating.toml").write_text(_GATING_INPUTS, encoding="utf-8")
    return folder


def _ocp_after(argv: list[str]) -> list[str]:
    """Run a command that must succeed in a fresh interpreter; return ``["OCP"]`` if loaded."""
    return _loaded_heavy_modules(argv, extra="assert code == cli.EXIT_OK, code", heavy=("OCP",))


@pytest.mark.parametrize(
    "command",
    [
        "info block.mrcast",
        "import block.stl --unit mm -o new.mrcast",
        "analyze block.mrcast --spacing-mm 10",
        "mesh block.mrcast --spacing-mm 10",
        "hot-spots block.mrcast",
        "gating block.mrcast --inputs gating.toml",
        "fill block.mrcast --flow-cm3-per-s 100 --ingate-mm 0 40 0 --spacing-mm 10",
        "set-mold block.mrcast --parting-height 10",
    ],
    ids=lambda command: command.split()[0],
)
def test_a_command_on_an_stl_model_does_not_load_ocp(
    command: str, stl_folder: Path, tmp_path: Path
) -> None:
    folder = shutil.copytree(stl_folder, tmp_path / "work")  # some commands change the project
    argv = [str(folder / word) if "." in word else word for word in command.split()]
    assert _ocp_after(argv) == []


def test_a_command_on_a_step_model_loads_ocp(tmp_path: Path) -> None:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model, project = tmp_path / "part.step", tmp_path / "part.mrcast"
    write_step(make_box_with_cylinder(), model)
    assert cli.main(["import", str(model), "-o", str(project)]) == cli.EXIT_OK
    assert _ocp_after(["info", str(project)]) == ["OCP"]


def test_a_profile_command_loads_no_model_libraries() -> None:
    # The command runs (and reports the missing directory) without reading a model.
    assert _loaded_heavy_modules(["profile", "show", "no-such-profile-dir"]) == []


def test_the_hardware_sizes_load_no_model_libraries() -> None:
    # ``mrf hardware`` itself asks the operating system, so only its formatting runs here.
    extra = "from mrfoundry.app import cli_hardware; cli_hardware._size(1024**3)"
    assert _loaded_heavy_modules(["--version"], extra=extra) == []


def test_the_report_format_choices_are_those_of_report_export() -> None:
    assert cli._REPORT_FORMATS == report_export.REPORT_FORMATS


def test_the_hardware_gib_is_the_one_of_hot_spot_cost() -> None:
    assert cli_hardware._BYTES_PER_GIB == hot_spot_cost.BYTES_PER_GIB
