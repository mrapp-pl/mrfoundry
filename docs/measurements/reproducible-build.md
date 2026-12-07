# Reproducibility of the PyInstaller onedir bundle

Question: do two independent builds of the same commit give the same bytes? This is a
measurement. Nothing was done to make the build reproducible, and the result is not a release
requirement.

Workflow: [`.github/workflows/build-reproducibility.yml`](../../.github/workflows/build-reproducibility.yml).
Two independent jobs (`build a`, `build b`) run the same steps as `build-windows.yml` up to the
bundle (`uv sync --all-packages --locked --no-dev --group installer` since PR #229, before that
without `--no-dev`; then `pyinstaller installer/mrfoundry.spec --noconfirm`), without a uv cache. A third job compares the
two `dist/mrfoundry/` folders with [`tools/compare_bundles.py`](../../tools/compare_bundles.py)
and writes `bundle-comparison.json` and `bundle-comparison.md` (artifact `bundle-comparison`).
`build-windows.yml` is not called twice through `workflow_call`, because both calls would upload
an artifact named `mrfoundry-onedir-windows`, and artifact names are unique within one run. The
build steps are duplicated instead.

## Result of one run

Run: [47734713826](https://github.com/mrapp-pl/mrfoundry/actions/runs/47734713826)
(event `pull_request` of PR #217, commit `9700afb`, 2026-12-07). `workflow_dispatch` was not
possible before the workflow file exists on `main`; the workflow runs on pull requests that
touch it, and that run is the one measured here. One run only: nothing here says how often the
differences recur.

Build environment, recorded by both jobs (identical in both):

| | |
| --- | --- |
| Runner image | `win25-vs2026` 20261129.326.1 |
| Python | 3.13.17 (tags/v3.13.17:64e080d, Oct 21 2026, 14:08:53) [MSC v.1944 64 bit (AMD64)] |
| PyInstaller | 6.22.3 |
| uv | 0.13.13 |
| `PYTHONHASHSEED`, `SOURCE_DATE_EPOCH` | not set (as in `build-windows.yml`) |

Comparison: 1875 files in both bundles, **1866 identical, 9 different**, none missing from B,
none extra in B. The bundles are not byte-identical.

| Group | Files | Where the bytes differ |
| --- | --- | --- |
| PE executables | `mrf.exe`, `mrfoundry.exe` | 3 bytes each |
| `base_library.zip` | 1 | 1,262,744 of 1,409,453 bytes, from offset 14 |
| `uv_cache.json` of three workspace packages | `mrf_app`, `mrf_mesh`, `mrf_report` (`*-0.0.0.dist-info/`) | 20 to 24 of 194 bytes, from offset 38 |
| `RECORD` of the same three packages | 3 | 42 bytes each, in the last line |

Full table with SHA-256 and sizes: the `bundle-comparison` artifact of the run (30 days).

## Causes

PyInstaller documents the general problem and two remedies in
[Creating a Reproducible Build](https://pyinstaller.org/en/stable/advanced-topics.html#creating-a-reproducible-build)
(Advanced Topics): two builds may not give bit-for-bit identical results even when all components
are the same; this affects compiled byte-code and PyInstaller's internal data structures; setting
`PYTHONHASHSEED` to a known integer before running PyInstaller addresses it; `SOURCE_DATE_EPOCH`
sets a custom timestamp; and the build timestamp in the PE headers of Windows executables is set
to the current time unless that is set.

- **PE executables.** Established. The first differing byte of `mrfoundry.exe` is at offset 264
  and of `mrf.exe` at 272, which is `e_lfanew + 8` in both files (`e_lfanew` is 256 and 264), the
  `TimeDateStamp` field of the PE file header. The values read from the two bundles differ by
  about 40 seconds (Unix seconds 1796610148 and 1796610190 for `mrfoundry.exe`). The other
  differing bytes are at `e_lfanew + 88`, the PE optional header `CheckSum` field, which follows
  from the changed content. Matches the PyInstaller documentation above (PE build timestamp is
  the current time).
- **`base_library.zip`.** Partly established. All 154 members are in both archives with identical
  CRC-32 and identical timestamps (1980-01-01), so the member contents are the same; the members
  are in a different order in the two archives, which shifts everything after the first
  differing member. The cause of the order is not isolated: the PyInstaller documentation names
  `PYTHONHASHSEED` as the source of nondeterminism in its internal data structures, which fits
  an order that depends on hash iteration, but no build with `PYTHONHASHSEED` set has been run.
  TODO(source): confirm with a run that sets `PYTHONHASHSEED`.
- **`uv_cache.json`.** Established from the content, not from PyInstaller documentation. The
  file is written by uv into the installed workspace packages and holds timestamps (seconds and
  nanoseconds since the epoch) of the source directory, for example 1796609984.925993900 in
  build A and 1796610010.160088900 in build B. It changes with the time the runner copied the
  sources, so it is not controlled by PyInstaller. TODO(source): why only `mrf_app`, `mrf_mesh`
  and `mrf_report` have the file in the bundle (the other workspace packages do not).
- **`RECORD`.** Established from the content. The only differing line is the one for
  `uv_cache.json` (its SHA-256 hash), so this group follows from the previous one.

## Not measured

Other runner images or dates, other Python patch versions, a build with `PYTHONHASHSEED` and
`SOURCE_DATE_EPOCH` set, the Inno Setup installer, and a second run of the same workflow.
