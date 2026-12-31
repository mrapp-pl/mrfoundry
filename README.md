# mrFOUNDRY

Tools for foundries. The first module is **Cast Design**. Given a casting model (STL/STEP), the program:

- identifies hot spots,
- proposes risers and a gating system,
- cites the source of every number,
- exports STEP solids and a report.

An AI assistant guides the conversation with the casting engineer, but all calculations are done by a deterministic rules engine.

> **Status:** early stage. What works on `main` today:
>
> - **Command line (`mrf`):** `import` (STL or STEP into a `.mrcast` project), `analyze` and `run` (distance-field analysis; `run` runs every step available today), `mesh` (the voxel grid of a project and its figures; nothing is stored), `info`, `set-mold` (mold top and parting plane), `set-alloy` (the alloy of a project, from a foundry profile or a materials directory), `hot-spots` (hot spots and feeding zones of a stored analysis; nothing is stored), `size-riser` (a cylindrical riser for a zone modulus you enter; nothing is stored), `gating` (the gating system of a project from a file with your inputs; not validated against measured pours; nothing is stored), `solidify` (a solidification simulation from a file with your inputs; not compared with measured castings; it writes a results file and stores nothing in the project), `fill` (an approximate preview of the order in which the casting fills; not compared with measured castings; nothing is stored), `report` (self-contained HTML report, or a draft PDF when the output name ends in `.pdf`), `export-step` (a stored solid to a STEP file), `propose-risers` (cylindrical risers for the feeding zones of a project, from the values you enter; the feeding distance is not checked; nothing is stored), `risers` (cylindrical risers from a file with your dimensions, fused with the stored solid and written as STEP), `profile` (`show` or `check` a foundry profile directory) and `hardware` (the processor, memory and OpenCL devices the program detects). See [docs/cli.md](docs/cli.md) and [docs/user/](docs/user/).
> - **Desktop app:** opens a casting model or a `.mrcast` project, runs the distance-field analysis, shows a slice of the field in 3D, sets the mold top and parting plane, finds hot spots and feeding zones (Analysis > Find hot spots, and a Feeding zones panel), calculates the gating system of a project from your inputs (Analysis > Gating inputs and Analysis > Calculate gating system; not validated against measured pours; nothing is stored in the project; Analysis > Export gating calculation writes the result to an HTML page or a draft PDF), saves the project, exports the report (HTML or draft PDF) and exports a STEP file (File > Export STEP); English and Polish interface. See [docs/desktop-app.md](docs/desktop-app.md) and [docs/user/](docs/user/).
> - **Windows installer:** an Inno Setup setup `.exe` with the app, `mrf.exe` and the `.mrcast` file association, built by CI. CI builds are unsigned. A release from a `v*` tag requires the signing secrets, which are not configured yet, and the tag build fails without them (step "Detect the code-signing configuration" in `.github/workflows/build-windows.yml`), so there is no release yet. See [installer/README.md](installer/README.md) and [docs/measurements/sprint0-installer.md](docs/measurements/sprint0-installer.md).
>
> The assistant is not implemented yet: `mrf-assistant` contains only read-only tools around existing calculations, the log of their calls, the loop that lets a model call them, the check of its answers, which puts the numbers in from the log and rejects typed ones, and an evaluation of its answers on test questions. No language model is connected. The `mrf-rules` package has cylindrical riser sizing functions: `mrf size-riser` calls them for a zone modulus you enter and `mrf propose-risers` for the feeding zones of a project; the app does not call them yet. Nothing proposes a gating system.

Rules for working on the code, including for AI agents, are in [AGENTS.md](AGENTS.md). To report a security vulnerability, see [SECURITY.md](SECURITY.md). Foundry terminology is in [docs/GLOSSARY.md](docs/GLOSSARY.md). The command-line tool is described in [docs/cli.md](docs/cli.md), the desktop app in [docs/desktop-app.md](docs/desktop-app.md). The `.mrcast` project file format is described in [docs/mrcast-format.md](docs/mrcast-format.md), the solidification results file in [docs/solidification-results-format.md](docs/solidification-results-format.md), the results file of the order of filling in [docs/filling-results-format.md](docs/filling-results-format.md). The foundry profile format is described in [docs/foundry-profile.md](docs/foundry-profile.md). The user guide starts at [docs/user/](docs/user/README.md).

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

| Workflow | File | When | What it runs |
| --- | --- | --- | --- |
| `CI` | `ci.yml` | Pushes to `main` and `integration/**`, pull requests, the merge queue. | On Ubuntu and Windows: the commands above, plus `tools/check_constants.py`, `tools/check_materials.py`, `tools/check_profile_locations.py`, `tools/check_profile.py` on every fixture profile, `tools/check_fixtures_manifest.py`, a build of `mrf-native` with compiler warnings as errors and, on Linux only, `tools/check_translations.py` (the `.ts` translation sources are complete; the `.qm` files are compiled, not committed) and an OpenCL detection check: it installs the PoCL CPU runtime and checks that `mrf hardware --json` finds a CPU OpenCL device. On a push to `main` of a commit that already passed `CI` in the merge queue, these checks are skipped; the run still installs the workspace and PoCL, to fill the caches. |
| `Geometry` | `geometry.yml` | Pushes to `main` and pull requests that change `packages/mrf-cad/`, the workspace packages it imports directly or through `mrf-workflow` (`mrf-core`, `mrf-geometry`, `mrf-project`, `mrf-workflow`, `mrf-mesh`, `mrf-analysis`, `mrf-solid`), `uv.lock`, `.python-version`, the root `pyproject.toml`, `conftest.py`, `.github/actions/setup-uv-qt/` or this workflow; daily; on demand. | The `mrf-cad` tests (OCP/OpenCASCADE) on Ubuntu and Windows. |
| `Nightly` | `nightly.yml` | Daily; on demand; pull requests that change this workflow, the benchmark tools or the hot-spot convergence report (paths listed in the file). | `pytest -m slow`, the M0 acceptance report, the mesh and hot-spot convergence reports of the T0 solids, and the EDT and hot-spot benchmarks with repetitions; a median time more than 20 % above the previous nightly is reported as a warning, never a failure. |
| `Python next` | `python-next.yml` | Daily; on demand; pull requests that change this workflow or `.github/actions/setup-uv-qt/**`. | `pytest -m "not slow"` on Python 3.14 (Ubuntu), with the versions in `uv.lock`. The job summary shows the Python version and the failed tests, or the locked packages without a wheel for 3.14; then the job fails before the tests. Not a required check. |
| `Build Windows` | `build-windows.yml` | Pull requests and pushes to `main` that change the bundle inputs (installer, licenses, package sources, dependencies, build tools and their tests, the bundled user guide and bibliography; paths listed in the file); on demand; called by `Release`. | PyInstaller onedir bundle, license notice check, smoke tests, an inventory of the native binaries in the bundle, the Inno Setup installer and install, upgrade and uninstall tests. Code signing only when `Release` asks for it on a `v*` tag. |
| `Release` | `release.yml` | `v*` tags; as a dry run, pull requests that change this workflow, `.github/actions/setup-uv-qt/**`, `build-windows.yml`, `tools/sbom_native.py`, the `tools/notices_*.py` modules that `tools/sbom_native.py` imports, `uv.lock`, `pyproject.toml`, `packages/*/pyproject.toml`, `installer/mrfoundry.spec`, `tools/check_bundle_tool_versions.py` or `tools/native_binaries_inventory.py`. | On a tag: checks that the tagged commit is on `main` and that the tag matches the app version, builds the Windows files, SBOMs and `SHA256SUMS`, and attests provenance. The dry run only builds and packages. It never creates a tag or a GitHub release. |
| `security` | `security.yml` | Pull requests; the merge queue; weekly; on demand. | `dependency-review` (pull requests only) and gitleaks over the repository history. |
| `Coverage` | `coverage.yml` | Weekly; on demand; pull requests that change this workflow or `.github/actions/setup-uv-qt/**`. | Line and branch coverage of `pytest -m "not slow"` on Ubuntu; a per-package table in the job summary and the HTML report as an artifact. A measurement, not a gate: there is no coverage threshold. |
| `STEP interop` | `step-interop.yml` | Pull requests that change the CAD, export, import, analysis, project or report code (paths listed in the file) or this workflow; weekly; on demand. | Opens the STEP files written by `mrf export-step` in FreeCAD (headless) and imports a FreeCAD STEP with `mrf import`; then builds a T0 project with its HTML report and adds the M1 acceptance table to the job summary (a progress meter, not a gate). |
| `Build reproducibility` | `build-reproducibility.yml` | On demand (optionally seeded with `PYTHONHASHSEED` and `SOURCE_DATE_EPOCH`); pull requests that change this workflow, `.github/actions/setup-uv-qt/**`, `tools/compare_bundles.py`, its test, `installer/mrfoundry.iss` or `installer/mrfoundry.spec`. | Builds the onedir bundle and the unsigned setup twice on Windows and lists the files that differ (`tools/compare_bundles.py`). A measurement, not a gate. |
| `golden-guard` | `golden-guard.yml` | Pull requests; the merge queue. | Pull requests, `tools/check_golden_pr.py`: a pull request that changes `tests/golden/` changes nothing else (rule 9 in [AGENTS.md](AGENTS.md)). Merge queue, `tools/check_work_balance.py --gate`: the hard stop for fixes in [docs/LIMITS.md](docs/LIMITS.md). |
| `workflow-lint` | `workflow-lint.yml` | Pull requests and pushes to `main` that change `.github/workflows/`, `.github/actions/`, `dependabot.yml` or `zizmor.yml`. | actionlint and zizmor (security audit, offline, config in `.github/zizmor.yml`) over the workflow files. |

CodeQL (Actions and Python) runs through GitHub's default setup, not a workflow file.

Tests marked `gui` are skipped when no Qt platform is available. On a headless Linux machine, set `QT_QPA_PLATFORM=offscreen` to run them.

## License

mrFOUNDRY is source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE).

- **Free:** personal study, research and hobby use, and use by the noncommercial organizations that the license names, such as schools, universities and public research organizations.
- **Commercial use**, including use in a foundry or another company, needs a separate commercial license. Write to `kontakt@mrapp.pl`.

This is a summary; the text in [LICENSE](LICENSE) applies. We do not accept external pull requests; see [CONTRIBUTING.md](CONTRIBUTING.md).

The Windows build bundles third-party libraries; their notices are generated by `tools/third_party_licenses.py` and installed as `licenses\THIRD-PARTY-NOTICES.txt`. The acknowledgements that their licenses require are listed in [docs/third-party-credits.md](docs/third-party-credits.md).
