# mrf-app

Desktop application of mrFOUNDRY Cast Design (PySide6 with a pyvistaqt 3D view).

## Run

```sh
uv run mrf-app
# or
uv run python -m mrfoundry.app
```

On a Linux machine without a display, use `xvfb-run -a uv run mrf-app`, or save a screenshot:

```sh
uv run python tools/screenshot_app.py app-en.png --language en
uv run python tools/screenshot_app.py app-pl.png --language pl
uv run python tools/screenshot_app.py preview-en.png --language en --analyze
# a project created from a model, analyzed and stored:
uv run python tools/screenshot_app.py project-en.png --model part.step --project part.mrcast --analyze
```

## Projects

The app works with `.mrcast` projects (see `mrf-project`):

- **File > New project from model...** asks for an STL or STEP file (and, for STL, its length unit), then for the project file; the model is imported as below and `mrfoundry.workflow.create_project_from_import` creates the project, as `mrf import` does.
- **File > Open project...** opens a `.mrcast` file; the stored model is imported again with `mrfoundry.workflow.import_casting_model_from_project`.
- **File > Save** writes the open project to its file. Analyses are stored when they finish, so the file is normally up to date already. Another program (for example `mrf analyze`) may have added analyses to the file while the window had it open, so Save reads the file again and merges with `mrfoundry.workflow.merge_stored_analyses`: no stored analysis is removed, and the "Project" panel then lists them all. A mold top, parting plane, alloy or project name changed only in the file (for example by `mrf set-mold`) is kept and shown; when the window changed the same setting to another value, the dialog "Project file changed" asks before anything is written. A file that now holds another casting model is not overwritten.
- **File > Open model...** shows a model without a project; analysis results are then not saved, and the status bar says so.

The "Project" panel lists the analyses stored in the open project: date, voxel spacing (one number, or its range when the voxel edges differ, with all three in the tool tip) and thinnest wall in millimeters (an estimate with its uncertainty, e.g. `38 ± 6`; a given wall as given; "not determined" when part of the solid is not resolved by the grid or separate bodies nearly touch), and the number of warnings. Selecting one shows its stored distance field, read from the results file under `results/` without recomputing it (`mrfoundry.workflow.load_distance_field`).

## Opening a casting model

**File > Open model...** opens an STL or STEP file (`.stl`, `.step`, `.stp`). The file goes through `mrfoundry.workflow.import_casting_model`, the same import as the `mrf` CLI, with the reader registry of `mrfoundry.app.model_readers` (STL from `mrf-geometry`, STEP from `mrf-cad`; ADR 0008). STL files carry no length unit, so the app asks for it (millimeters preselected); STEP files declare their own. The "Casting model" panel shows the file, its unit, the size in millimeters and the import warnings (for example an implausible size, a sign of a wrong unit, or a surface that is not watertight); the status bar counts the warnings. The window keeps the imported `SurfaceMesh` (in meters) for Analyze.

## Distance-field preview

**Analysis > Analyze** (also on the tool bar) computes the distance field of the shown casting model (the demo solid, an opened model or the model of the open project, in meters). The app does not compute it itself: it calls `mrfoundry.workflow`, the same layer as the `mrf` CLI, so the app and `mrf analyze` show the same numbers.

- With a project open, `mrfoundry.workflow.run_distance_analysis` (the function behind `mrf analyze`) analyzes the project's model and stores the entry and the distance field in the project.
- Without a project, `mrfoundry.workflow.analyze_casting_model` runs the same analysis and nothing is stored.

Either way, `mrfoundry.mesh.generate_voxel_grid` generates the voxel grid with automatic spacing (at least 4 voxels across the thinnest wall, ADR 0007) and `mrfoundry.analysis` computes the distance field on it. The analysis runs in a background `QThread` (`mrfoundry.app.analysis_worker`); the window stays responsive and shows the stage in the status bar with a busy indicator. The result is shown as one voxel layer along a chosen axis (slider in the "Distance field" panel), colored with a legend in millimeters. The panel also lists the grid parameters, the thinnest wall (an estimate is shown with its stated uncertainty of two voxels, rounded to a sensible number of digits, the same digits `mrf analyze` and `mrf info` print; no figure when part of the solid is not resolved by the grid) and any warnings from the grid generator (for example, fewer than 4 voxels across a wall). Values are in meters internally; the app converts them to millimeters only for display.

## Start-up smoke test and computers without OpenGL

`uv run mrf-app --smoke-test [--smoke-test-log PATH]` builds the main window, renders one frame, builds the STL and STEP readers, switches the UI language and exits with 0 on success (see `mrfoundry.app.smoke_test`). The Windows installer build in CI runs it on the bundled app ([installer/README.md](../../installer/README.md)).

The 3D view needs OpenGL 3.2. At start the app checks for it (`mrfoundry.app.opengl`); without it (no GPU driver) the window opens with a message in place of the 3D view instead of crashing. Models still open and Analyze still computes the distance field: the field panel shows its numbers, without the slice and the legend, and the status bar says that the 3D view is not available. `MRF_APP_DISABLE_3D_VIEW=1` forces that mode.

## User interface languages

English is the source language: every user-visible string in the code is English and goes through `self.tr()`. The Polish UI comes from Qt translation files in `src/mrfoundry/app/i18n/`:

- `mrfoundry_app_pl.ts`: editable XML source; use the Polish terms from [docs/GLOSSARY.md](../../docs/GLOSSARY.md),
- `mrfoundry_app_pl.qm`: compiled file that Qt loads. It is not committed (git-ignored): `pyside6-lrelease` builds it from the `.ts` file. The build hook of this package ([`hatch_build.py`](hatch_build.py), a [hatchling custom build hook](https://hatch.pypa.io/latest/plugins/build-hook/custom/)) compiles it on every wheel build, including the editable install that `uv sync` makes; the `cache-keys` in `pyproject.toml` make uv rebuild (and so recompile) when a `.ts` file changes. CI and the Windows build also run `uv run python -m mrfoundry.app.translation_build` before the tests and before PyInstaller. When the app or a test needs the file and it is missing or older than the `.ts` file, `mrfoundry.app.languages.ensure_translation_binary` compiles it on the fly; when that is not possible the app stays in English and logs a warning.

The user switches the language in the Language menu; the UI is retranslated at once and the choice is stored with `QSettings`.

After adding or changing a `tr()` string, update the `.ts` file from the repository root (lupdate reads every module of the package, so strings in new modules are picked up too):

```sh
uv run pyside6-lupdate packages/mrf-app/src/mrfoundry/app/*.py \
    -source-language en -target-language pl -no-obsolete -locations none \
    -ts packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts
# translate the new entries (edit the .ts file, or: uv run pyside6-linguist <the .ts file>)
# optional: compile the .qm file now (the app and the tests also do it when needed)
uv run python -m mrfoundry.app.translation_build
```

Commit only the `.ts` file. `tests/test_translations.py` and `tools/check_translations.py` fail when the `.ts` file is out of date with the code (a `tr()` text missing, or a text no longer in the code) or has unfinished or empty entries. Do not call `tr()` inside an f-string: `pyside6-lupdate` misses most of these calls, and `tools/check_translations.py` refuses it. On a merge conflict in the `.ts` file keep the messages of both sides, then run both checks.
