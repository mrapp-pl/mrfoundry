# mrFOUNDRY

Tools for foundries. The first module is **Cast Design**. Given a casting model (STL/STEP), the program:

- identifies hot spots,
- proposes risers and a gating system,
- cites the source of every number,
- exports STEP solids and a report.

An AI assistant guides the conversation with the casting engineer, but all calculations are done by a deterministic rules engine.

> **Status:** early stage. What works on `main` today:
>
> - **Command line (`mrf`):** `import` (STL or STEP into a `.mrcast` project), `analyze` and `run` (distance-field analysis; `run` runs every step available today), `info`, `set-mold` (mold top and parting plane), `hot-spots` (hot spots and feeding zones of a stored analysis; nothing is stored), `report` (self-contained HTML report, or a draft PDF when the output name ends in `.pdf`) and `export-step` (a stored solid to a STEP file). See [docs/cli.md](docs/cli.md) and [docs/user/](docs/user/).
> - **Desktop app:** opens a casting model or a `.mrcast` project, runs the distance-field analysis, shows a slice of the field in 3D, sets the mold top and parting plane, finds hot spots and feeding zones (Analysis > Find hot spots, and a Feeding zones panel), saves the project, exports the report (HTML or draft PDF) and exports a STEP file (File > Export STEP); English and Polish interface. See [docs/desktop-app.md](docs/desktop-app.md) and [docs/user/](docs/user/).
> - **Windows installer:** an Inno Setup setup `.exe` with the app, `mrf.exe` and the `.mrcast` file association, built by CI. CI builds are unsigned. A release from a `v*` tag requires the signing secrets, which are not configured yet, and the tag build fails without them (`.github/workflows/build-windows.yml:134`), so there is no release yet. See [installer/README.md](installer/README.md) and [docs/measurements/sprint0-installer.md](docs/measurements/sprint0-installer.md).
>
> The assistant is not implemented yet: `mrf-assistant` contains only a docstring. The `mrf-rules` package has a cylindrical riser sizing function, but the app and the CLI do not call it yet, so the rules package does not propose risers or gating.

Rules for working on the code, including for AI agents, are in [AGENTS.md](AGENTS.md). Foundry terminology is in [docs/GLOSSARY.md](docs/GLOSSARY.md). The command-line tool is described in [docs/cli.md](docs/cli.md), the desktop app in [docs/desktop-app.md](docs/desktop-app.md). The `.mrcast` project file format is described in [docs/mrcast-format.md](docs/mrcast-format.md). The foundry profile format is described in [docs/foundry-profile.md](docs/foundry-profile.md). The user guide starts at [docs/user/](docs/user/README.md).

## Development

The code is a [uv](https://docs.astral.sh/uv/) workspace (Python 3.13). The packages live in `packages/` and share the `mrfoundry` import namespace.

```sh
uv sync --all-packages
```

Run these checks before every commit (rule 8 in [AGENTS.md](AGENTS.md)); CI runs the same ones on Ubuntu and Windows, plus the import contracts:

```sh
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest -m "not slow"
uv run lint-imports
```

Workflows in [`.github/workflows/`](.github/workflows/):

| Workflow | What it runs |
| --- | --- |
| `CI` | On pushes to `main` and `integration/**` and on pull requests, on Ubuntu and Windows: the commands above plus `tools/check_constants.py` and, on Linux only, `tools/check_translations.py` (the `.ts` translation sources are complete; the `.qm` files are compiled, not committed). |
| `Geometry` | The `mrf-cad` tests (OCP/OpenCASCADE): on changes to that package (pushes to `main`, pull requests) and nightly. |
| `Nightly` | Daily and on demand: `pytest -m slow`, the M0 acceptance report, the mesh convergence study and the EDT benchmark with repetitions; a median time more than 20 % above the previous nightly is reported as a warning, never a failure. |
| `Build Windows` | On pull requests, on pushes to `main` that change the bundle inputs (installer, package sources, dependencies, build tools) and on demand: PyInstaller onedir bundle, license notice check, smoke tests, an inventory of the native binaries in the bundle, the Inno Setup installer and install, upgrade and uninstall tests. |
| `Release` | On `v*` tags: checks that the tag matches the app version, builds the Windows files, SBOMs and `SHA256SUMS`, and attests provenance. On pull requests that change the release or build workflow it runs as a dry run. It never creates a tag or a GitHub release. |
| `security` | `dependency-review` on pull requests, and gitleaks on pull requests and weekly. |

CodeQL (Actions and Python) runs through GitHub's default setup, not a workflow file.

Tests marked `gui` are skipped when no Qt platform is available. On a headless Linux machine, set `QT_QPA_PLATFORM=offscreen` to run them.

## License

**This repository does not have a license yet.** Default copyright law applies, which means all rights are reserved. You may read the code, but you may not copy, modify or distribute it.

Until a license is chosen, we do not accept external pull requests.

The Windows build bundles third-party libraries; their notices are generated by `tools/third_party_licenses.py` and installed as `licenses\THIRD-PARTY-NOTICES.txt`. The acknowledgements that their licenses require are listed in [docs/third-party-credits.md](docs/third-party-credits.md).
