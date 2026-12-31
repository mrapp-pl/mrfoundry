"""STEP interoperability check with FreeCAD (headless), for the M1 criterion "STEP opens in CAD".

FreeCAD uses the same geometry kernel as mrFOUNDRY (OpenCASCADE), so this is NOT the
independent second-program check; see ``docs/measurements/step-interop.md``. It is a
repeatable regression check of our STEP writer and reader against a second OCCT-based
application with its own STEP translation code.

Steps (``run``), all in one work directory:

1. Build test solids with mrf-cad (a box with a cylinder, three T0 solids, a casting fused
   with a cylindrical riser, the same casting fused with two risers, the two risers alone as
   a compound of two solids, and the PLACEHOLDER T1 and T4 solids), write each as a STEP
   file and import it with ``mrf import``. The two risers are :class:`RiserSpec` records
   (version 1, :func:`riser_specs`) built with ``build_risers`` and
   ``riser_solids_from_specs``, the path the app uses for a casting with risers.
2. ``mrf export-step`` each project as AP214 and AP242 (the "ours" files).
3. ``freecadcmd`` opens every "ours" file (``tools/step_interop_freecad_probe.py``): valid
   shape, number of solids and faces, volume; it writes each shape back as a STEP file.
4. Forward check: the FreeCAD measurements equal what our code reports for the solid.
5. Reverse check: each FreeCAD-written file goes through ``mrf import`` and
   ``mrf export-step``; the solid read back has the same solids, faces and volume.

Volumes are compared with :data:`mrfoundry.cad.STEP_VERIFY_RTOL`, the repository's bound for
B-rep volume and area (``mrf export-step`` uses it for its own read-back check).

Usage (workspace synced; FreeCAD installed, ``freecadcmd`` on PATH)::

    uv run python tools/step_interop_freecad.py run WORK_DIR [--freecadcmd freecadcmd]

Writes ``WORK_DIR/report.json`` and ``WORK_DIR/report.md`` (also appended to
``$GITHUB_STEP_SUMMARY`` when set). Exit code 1 when any check fails. When the FreeCAD console
executable cannot be found (a name not on PATH, or a path that is not an executable file), the
tool prints one ``error:`` line and exits with code 2 before it builds any model. The
comparison functions at the top of this file need no FreeCAD and no OCP (unit tested).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMAS = ("AP214", "AP242")
PROBE = Path(__file__).resolve().with_name("step_interop_freecad_probe.py")


def relative_difference(measured: float, expected: float) -> float:
    """``|measured - expected| / |expected|``; infinite when ``expected`` is 0 and they differ."""
    if measured == expected:
        return 0.0
    if expected == 0.0:
        return math.inf
    return abs(measured - expected) / abs(expected)


def compare_measurement(
    measured: Mapping[str, Any], expected: Mapping[str, Any], rtol: float
) -> list[str]:
    """List the problems of a measured shape against the expected one (empty list = pass).

    Both mappings carry ``solids`` (int), ``faces`` (int), ``volume_m3`` (float); ``measured``
    may also carry ``valid`` (bool), which must be true when present.
    """
    problems: list[str] = []
    if "valid" in measured and not measured["valid"]:
        problems.append("shape is not valid")
    for key in ("solids", "faces"):
        if measured[key] != expected[key]:
            problems.append(f"{key}: got {measured[key]}, expected {expected[key]}")
    diff = relative_difference(float(measured["volume_m3"]), float(expected["volume_m3"]))
    if not diff <= rtol:  # also catches NaN
        problems.append(
            f"volume: got {measured['volume_m3']!r} m3, expected {expected['volume_m3']!r} m3 "
            f"(relative difference {diff:.3g} > {rtol:g})"
        )
    return problems


def render_markdown(rows: Sequence[Mapping[str, Any]], freecad_version: str, rtol: float) -> str:
    """Markdown table of the checks. Each row has ``check``, ``file``, ``solids``, ``faces``,
    ``volume_m3``, ``expected_volume_m3``, ``rel_diff``, ``problems`` (list)."""
    lines = [
        "## STEP interoperability with FreeCAD",
        "",
        f"FreeCAD {freecad_version}; volume tolerance {rtol:g} (relative).",
        "",
        "| check | file | solids | faces | volume (m3) | expected (m3) | rel. diff | result |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        result = "pass" if not row["problems"] else "FAIL: " + "; ".join(row["problems"])
        lines.append(
            f"| {row['check']} | {row['file']} | {row['solids']} | {row['faces']} | "
            f"{row['volume_m3']:.10g} | {row['expected_volume_m3']:.10g} | "
            f"{row['rel_diff']:.3g} | {result} |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------
# Everything below needs the workspace (OCP through mrfoundry.cad) and FreeCAD.


def _mrf(*args: str) -> str:
    """Run the ``mrf`` CLI; raise with its output on a non-zero exit code."""
    command = [sys.executable, "-m", "mrfoundry.app.cli", *args]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    print(f"$ mrf {' '.join(args)}\n{done.stdout}{done.stderr}", flush=True)
    if done.returncode != 0:
        raise RuntimeError(f"mrf {args[0]} failed with exit code {done.returncode}")
    return done.stdout


def _signature(path: Path) -> dict[str, Any]:
    from mrfoundry.cad import read_step, shape_signature

    sig = shape_signature(read_step(path))
    return {"solids": sig.solids, "faces": sig.faces, "volume_m3": sig.volume_m3}


def riser_specs() -> tuple[Any, ...]:
    """The two :class:`mrfoundry.core.risers.RiserSpec` records of the riser test solids.

    Test dimensions without a source (the same as
    ``packages/mrf-cad/tests/test_casting_with_risers.py`` and ``test_build_risers.py``), not
    engineering values: two risers on the top face of a 0.2 x 0.15 x 0.1 m box, one with a
    neck (``with_neck``) and one without (``without_neck``). Needs only ``mrf-core``.
    """
    from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec

    up = (0.0, 0.0, 1.0)
    return (
        RiserSpec(
            id="with_neck",
            kind="open",
            dimensions=RiserDimensions(
                body_d_m=0.06, body_h_m=0.09, neck=RiserNeck(d_m=0.04, h_m=0.015)
            ),
            placement=RiserPlacement(base_m=(0.05, 0.075, 0.1), axis=up),
        ),
        RiserSpec(
            id="without_neck",
            kind="open",
            dimensions=RiserDimensions(body_d_m=0.05, body_h_m=0.08, neck=None),
            placement=RiserPlacement(base_m=(0.15, 0.075, 0.1), axis=up),
        ),
    )


def _models() -> dict[str, Any]:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    from mrfoundry.cad import (
        fuse_with_casting,
        make_box_with_cylinder,
        make_cylindrical_riser,
        make_t0_solid,
    )
    from mrfoundry.cad.placeholder_parts import make_placeholder_solid
    from mrfoundry.cad.risers import build_risers, riser_solids_from_specs
    from mrfoundry.geometry import t0

    # Test dimensions without a source (same as packages/mrf-cad/tests/test_cylindrical_riser.py):
    # a 0.2 x 0.15 x 0.1 m box with a cylindrical riser and neck fused on its top face.
    casting = BRepPrimAPI_MakeBox(0.2, 0.15, 0.1).Shape()
    riser = make_cylindrical_riser(0.06, 0.09, 0.04, 0.015, (0.1, 0.075, 0.1), (0.0, 0.0, 1.0))
    # Two risers on the top face of the same box, from RiserSpec records (riser_specs): fused
    # with the casting, and alone as a compound of two separate solids.
    specs = riser_specs()

    return {
        "box_with_cylinder": make_box_with_cylinder(),
        "t0_l_junction": make_t0_solid(t0.l_junction(0.02, 0.1, 0.05)),
        "t0_cylinder": make_t0_solid(t0.cylinder(0.03, 0.08)),
        "t0_sphere": make_t0_solid(t0.sphere(0.04)),
        "casting_with_riser": fuse_with_casting(casting, riser),
        "casting_with_two_risers": build_risers(casting, specs),
        "riser_solids": riser_solids_from_specs(specs),
        # PLACEHOLDER solids (not real T1/T4 geometry; only the envelope comes from PLAN.md).
        "t1_placeholder": make_placeholder_solid("t1"),
        "t4_placeholder": make_placeholder_solid("t4"),
    }


def _run_freecad(freecadcmd: str, files: Sequence[Path], out_dir: Path, result: Path) -> Any:
    env = dict(os.environ)
    env["STEP_INTEROP_FILES"] = os.pathsep.join(str(f) for f in files)
    env["STEP_INTEROP_OUT_DIR"] = str(out_dir)
    env["STEP_INTEROP_RESULT"] = str(result)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    done = subprocess.run(
        [freecadcmd, str(PROBE)], env=env, capture_output=True, text=True, check=False
    )
    print(done.stdout, done.stderr, flush=True)
    if done.returncode != 0 or not result.is_file():
        raise RuntimeError(f"freecadcmd failed (exit code {done.returncode}, no result file)")
    return json.loads(result.read_text(encoding="utf-8"))


def run(work: Path, freecadcmd: str) -> int:
    from mrfoundry.cad import STEP_VERIFY_RTOL, shape_signature, write_step

    rtol = STEP_VERIFY_RTOL
    for sub in ("in", "ours", "fc", "projects", "back"):
        (work / sub).mkdir(parents=True, exist_ok=True)

    expected: dict[str, dict[str, Any]] = {}
    ours: list[Path] = []
    for name, shape in _models().items():
        sig = shape_signature(shape)
        expected[name] = {"solids": sig.solids, "faces": sig.faces, "volume_m3": sig.volume_m3}
        source = work / "in" / f"{name}.step"
        write_step(shape, source, verify=True)
        project = work / "projects" / f"{name}.mrcast"
        _mrf("import", str(source), "-o", str(project), "--force")
        for schema in SCHEMAS:
            target = work / "ours" / f"{name}.{schema}.step"
            _mrf("export-step", str(project), "-o", str(target), "--schema", schema, "--force")
            ours.append(target)

    freecad = _run_freecad(freecadcmd, ours, work / "fc", work / "freecad-forward.json")
    version = f"{freecad['freecad_version']} (build {freecad['freecad_build']})"
    rows: list[dict[str, Any]] = []

    def add(
        check: str, file: Path, measured: Mapping[str, Any], reference: Mapping[str, Any]
    ) -> None:
        problems = compare_measurement(measured, reference, rtol)
        rows.append(
            {
                "check": check,
                "file": file.name,
                "solids": measured["solids"],
                "faces": measured["faces"],
                "volume_m3": measured["volume_m3"],
                "expected_volume_m3": reference["volume_m3"],
                "rel_diff": relative_difference(measured["volume_m3"], reference["volume_m3"]),
                "problems": problems,
            }
        )

    for record in freecad["files"]:
        path = Path(record["file"])
        add("ours -> FreeCAD", path, record, expected[path.name.split(".")[0]])

    for record in freecad["files"]:
        name = Path(record["file"]).name.split(".")[0]
        written = Path(record["written"])
        project = work / "projects" / f"fc-{written.stem}.mrcast"
        _mrf("import", str(written), "-o", str(project), "--force")
        back = work / "back" / written.name
        _mrf("export-step", str(project), "-o", str(back), "--force")
        add("FreeCAD -> ours", written, _signature(back), expected[name])

    (work / "report.json").write_text(
        json.dumps({"freecad": version, "rtol": rtol, "rows": rows}, indent=2), encoding="utf-8"
    )
    markdown = render_markdown(rows, version, rtol)
    (work / "report.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(markdown)
    return 1 if any(row["problems"] for row in rows) else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    runner = commands.add_parser("run", help="run all checks")
    runner.add_argument("work", type=Path, help="work directory (created)")
    runner.add_argument("--freecadcmd", default="freecadcmd", help="FreeCAD console executable")
    args = parser.parse_args(argv)
    # Resolve FreeCAD first: building and exporting the models takes a while, and a missing
    # executable found only afterwards would end in a traceback.
    freecadcmd = shutil.which(args.freecadcmd)
    if freecadcmd is None:
        print(f"error: FreeCAD console executable not found: {args.freecadcmd}", file=sys.stderr)
        return 2
    return run(args.work, freecadcmd)


if __name__ == "__main__":
    raise SystemExit(main())
