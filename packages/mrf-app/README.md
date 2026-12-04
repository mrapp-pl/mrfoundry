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
```

## Distance-field preview

**Analysis > Analyze** (also on the tool bar) computes the distance field of the shown casting model (the demo solid or an opened STL; File > Open STL asks for the file's length unit, and the model is converted to meters):

1. `mrfoundry.mesh.generate_voxel_grid` generates the voxel grid with automatic spacing (at least 4 voxels across the thinnest wall, ADR 0007),
2. `mrfoundry.analysis.edt_field.distance_field_m` computes the Euclidean distance transform on it.

Both steps run in a background `QThread`; the window stays responsive and shows the stage in the status bar with a busy indicator. The result is shown as one voxel layer along a chosen axis (slider in the "Distance field" panel), colored with a legend in millimeters. The panel also lists the grid parameters and any warnings from the grid generator (for example, fewer than 4 voxels across a wall). Values are in meters internally; the app converts them to millimeters only for display.

## User interface languages

English is the source language: every user-visible string in the code is English and goes through `self.tr()`. The Polish UI comes from Qt translation files in `src/mrfoundry/app/i18n/`:

- `mrfoundry_app_pl.ts`: editable XML source; use the Polish terms from [docs/GLOSSARY.md](../../docs/GLOSSARY.md),
- `mrfoundry_app_pl.qm`: compiled file that Qt loads; committed, so the app runs from a checkout without a build step.

The user switches the language in the Language menu; the UI is retranslated at once and the choice is stored with `QSettings`.

After adding or changing a `tr()` string, update both files from the repository root (lupdate reads every module of the package, so strings in new modules are picked up too):

```sh
uv run pyside6-lupdate packages/mrf-app/src/mrfoundry/app/*.py \
    -source-language en -target-language pl -no-obsolete -locations none \
    -ts packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts
# translate the new entries (edit the .ts file, or: uv run pyside6-linguist <the .ts file>)
uv run pyside6-lrelease packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts \
    -qm packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.qm
```

`tests/test_translations.py` fails when the `.ts` file is out of date with the code, has unfinished entries, or does not match the `.qm` file.
