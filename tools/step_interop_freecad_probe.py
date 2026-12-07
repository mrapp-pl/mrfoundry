"""Probe that runs inside FreeCAD (``freecadcmd``): reads STEP files and measures them.

Not imported by mrFOUNDRY and not run by pytest: it needs FreeCAD's Python (``FreeCAD`` and
``Part`` modules), which is a different interpreter from the project's. It is started by
``tools/step_interop_freecad.py``, which owns all comparison logic and passes the work through
environment variables (``freecadcmd`` does not forward command-line arguments reliably):

``STEP_INTEROP_FILES``   path-separated list of STEP files to read
``STEP_INTEROP_OUT_DIR`` directory where each shape is written back as ``<stem>.step``
``STEP_INTEROP_RESULT``  JSON file to write: FreeCAD version and, per file, the measurements

FreeCAD's ``Part`` module works in millimeters; volumes are converted to cubic meters here, so
the JSON is in SI like the rest of the repository.
"""

import json
import os
from pathlib import Path

import FreeCAD  # type: ignore[import-not-found]  # FreeCAD's own Python
import Part  # type: ignore[import-not-found]

_MM3_TO_M3 = 1e-9


def _measure(path: str, out_dir: Path) -> dict[str, object]:
    shape = Part.read(path)
    record = {
        "file": path,
        "valid": bool(shape.isValid()),
        "solids": len(shape.Solids),
        "faces": len(shape.Faces),
        "volume_m3": shape.Volume * _MM3_TO_M3,
    }
    written = out_dir / (Path(path).stem + ".step")
    shape.exportStep(str(written))
    record["written"] = str(written)
    return record


def _main() -> None:
    files = [name for name in os.environ["STEP_INTEROP_FILES"].split(os.pathsep) if name]
    out_dir = Path(os.environ["STEP_INTEROP_OUT_DIR"])
    out_dir.mkdir(parents=True, exist_ok=True)
    version = FreeCAD.Version()
    result = {
        "freecad_version": ".".join(version[:3]),
        "freecad_build": version[3],
        "files": [_measure(name, out_dir) for name in files],
    }
    Path(os.environ["STEP_INTEROP_RESULT"]).write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )


# freecadcmd does not set __name__ to "__main__" in every version, so no guard here.
_main()
