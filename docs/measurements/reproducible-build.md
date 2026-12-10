# Reproducibility of the PyInstaller onedir bundle

Question: do two independent builds of the same commit give the same bytes? This is a
measurement. The first run changes nothing in the build; the second run sets `PYTHONHASHSEED` and
`SOURCE_DATE_EPOCH` (see "Seeded run"). Neither result is a release requirement.

Workflow: [`.github/workflows/build-reproducibility.yml`](../../.github/workflows/build-reproducibility.yml).
Two independent jobs (`build a`, `build b`) run the same steps as `build-windows.yml` up to the
bundle (`uv sync --all-packages --locked --no-dev --group installer` since PR #229, before that
without `--no-dev`; then `pyinstaller installer/mrfoundry.spec --noconfirm`), without a uv cache. A third job compares the
two `dist/mrfoundry/` folders with [`tools/compare_bundles.py`](../../tools/compare_bundles.py)
and writes `bundle-comparison.json` and `bundle-comparison.md` (artifact `bundle-comparison`).
`build-windows.yml` is not called twice through `workflow_call`, because both calls would upload
an artifact named `mrfoundry-onedir-windows`, and artifact names are unique within one run. The
build steps are duplicated instead.

## Result of the unseeded run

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
  an order that depends on hash iteration. The seeded run below settles it (member order no
  longer differs once `PYTHONHASHSEED=0` is set).
- **`uv_cache.json`.** Established from the content, not from PyInstaller documentation. The
  file is written by uv into the installed workspace packages and holds timestamps (seconds and
  nanoseconds since the epoch) of the source directory, for example 1796609984.925993900 in
  build A and 1796610010.160088900 in build B. It changes with the time the runner copied the
  sources, so it is not controlled by PyInstaller. TODO(source): why only `mrf_app`, `mrf_mesh`
  and `mrf_report` have the file in the bundle (the other workspace packages do not).
- **`RECORD`.** Established from the content. The only differing line is the one for
  `uv_cache.json` (its SHA-256 hash), so this group follows from the previous one.

## Seeded run

The workflow has a `workflow_dispatch` input `seeded` (boolean, default false). When true, both
build jobs write `PYTHONHASHSEED=0` and `SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)` to
`GITHUB_ENV` right after checkout, before `uv sync` and PyInstaller; the "Record the build
environment" step logs them. Default behavior (unseeded) is unchanged, and `build-windows.yml` is
not touched.

Run: [47737864822](https://github.com/mrapp-pl/mrfoundry/actions/runs/47737864822)
(event `pull_request` of PR #225, 2026-12-07). The seeded setting was forced for that run by a
temporary commit that is not part of the merged change. Both jobs recorded `PYTHONHASHSEED: 0`
and `SOURCE_DATE_EPOCH: 1796611592`; the other environment values equal the unseeded run. On a
`pull_request` run the checkout is the merge commit, so the epoch is that commit's timestamp; on
a `workflow_dispatch` run it is the timestamp of the dispatched commit. One run only.

Comparison: 1881 files in both bundles (the unseeded run had 1875, on a different commit),
**1875 identical, 6 different**, none missing or extra.

| Group | Unseeded run | Seeded run |
| --- | --- | --- |
| `mrf.exe`, `mrfoundry.exe` | differ (PE `TimeDateStamp`, `CheckSum`) | identical |
| `base_library.zip` | differs (member order) | identical |
| `uv_cache.json` of `mrf_app`, `mrf_mesh`, `mrf_report` | differ | still differ (A 194 bytes, B 192 bytes) |
| `RECORD` of the same three packages | differ | still differ (42 to 44 bytes) |

Reading, against the PyInstaller section cited above:

- **PE executables: gone.** Consistent with the documented behavior that the PE header timestamp
  is the current time unless `SOURCE_DATE_EPOCH` is set; the `CheckSum` difference followed from
  it.
- **`base_library.zip`: gone.** The documentation names `PYTHONHASHSEED` for PyInstaller's
  internal data structures. Both variables were set together, so the run shows that the pair
  removes the difference, not which one does it. This resolves the earlier TODO(source) on the
  member order.
- **`uv_cache.json` and `RECORD`: remain.** uv writes these files when it installs the workspace
  packages, before PyInstaller runs, and the PyInstaller documentation does not cover them. The
  `RECORD` difference is the line for `uv_cache.json`, as before. The files now also differ in
  size (194 against 192 bytes), which they did not in the unseeded run. The PR run's files were
  not inspected, so the length difference there is not explained; the field that differs is
  shown in "Seeded run on main" below.

## Seeded run on main

Run: [47739986767](https://github.com/mrapp-pl/mrfoundry/actions/runs/47739986767)
(event `workflow_dispatch` with `seeded=true`, commit `748073a`, 2026-12-07). Both build jobs
recorded `PYTHONHASHSEED: 0` and `SOURCE_DATE_EPOCH: 1796612737`, runner image `win25-vs2026`
20261129.326.1, Python 3.13.17, PyInstaller 6.22.3, uv 0.13.13 (f213d1e48 2026-12-04). All equal
the unseeded and PR runs except the epoch, which here is the timestamp of the dispatched commit,
not of a merge commit. One run only.

Comparison: 1883 files in both bundles, **1877 identical, 6 different**, none missing from B,
none extra in B. Same count as the PR run, and the same kind of files: three `uv_cache.json` and
their three `RECORD` files.

| File (under `_internal/`) | Size A / B | Differing bytes | First difference at |
| --- | --- | ---: | ---: |
| `mrf_app-0.0.0.dist-info/uv_cache.json` | 194 / 194 | 20 | 40 |
| `mrf_mesh-0.0.0.dist-info/uv_cache.json` | 194 / 194 | 18 | 40 |
| `mrf_report-0.0.0.dist-info/uv_cache.json` | 194 / 194 | 18 | 40 |
| `mrf_app-0.0.0.dist-info/RECORD` | 995 / 995 | 43 | 947 |
| `mrf_mesh-0.0.0.dist-info/RECORD` | 747 / 747 | 42 | 700 |
| `mrf_report-0.0.0.dist-info/RECORD` | 765 / 765 | 41 | 717 |

Difference from the PR run: there the `uv_cache.json` files were 194 bytes in A and 192 in B;
here all six are 194 bytes in both builds. `mrf.exe`, `mrfoundry.exe` and `base_library.zip` are
identical again, so the seeded result does not depend on the epoch being a merge commit.

### Which field of `uv_cache.json` differs

Read from the `repro-bundle-a` and `repro-bundle-b` artifacts of this run. The file is
`{"timestamp":{secs,nanos},"commit":null,"tags":null,"env":{},"directories":{"src":{secs,nanos}}}`
(`secs_since_epoch`, `nanos_since_epoch`). `commit`, `tags` and `env` are identical in A and B;
only the two timestamps differ:

| Package | `timestamp` A | `timestamp` B | `directories.src` A | `directories.src` B |
| --- | --- | --- | --- | --- |
| `mrf_app` | 1796612913.391500100 | 1796612769.503693000 | 1796612913.391500100 | 1796612769.503693000 |
| `mrf_mesh` | 1796612913.421112300 | 1796612769.523357700 | 1796612913.421112300 | 1796612769.525379000 |
| `mrf_report` | 1796612913.428898700 | 1796612769.529421800 | 1796612913.428898700 | 1796612769.529421800 |

The values are about 144 seconds apart between A and B and later than `SOURCE_DATE_EPOCH`, so the
seed does not reach them. They look like file times of the checked-out sources taken when uv
installs the workspace packages (consistent with the unseeded reading above; the uv code was not
inspected). `RECORD` differs only through this: for `mrf_app`, the two `RECORD` files are
identical once the SHA-256 on the `uv_cache.json` line is masked (checked for `mrf_app` only; the
other two `RECORD` files were not diffed). TODO(source): why only `mrf_app`, `mrf_mesh` and
`mrf_report` have the file in the bundle.

## Pinned interpreter run

The workflow pins the interpreter as `build-windows.yml` does: `PYTHON_BUILD_VERSION` and
`UV_PYTHON` are `3.13.17` and `UV_PYTHON_DOWNLOADS` is `never` (before this change it was
`automatic`). Run: [47981453312](https://github.com/mrapp-pl/mrfoundry/actions/runs/47981453312)
(event `workflow_dispatch` with `seeded=true`, branch `ci/l1-repro-pinned-python`, commit
`cb9d99c`, 2026-12-08). All three jobs succeeded. Both build jobs recorded runner image
`win25-vs2026` 20261129.326.1, Python 3.13.17 (`tags/v3.13.17:64e080d`, MSC v.1944 64 bit),
`python executable` `D:\a\mrfoundry\mrfoundry\.venv\Scripts\python.exe`, PyInstaller 6.22.3, uv
0.13.13, `PYTHONHASHSEED: 0` and `SOURCE_DATE_EPOCH: 1796700404`.

Comparison: bundles **1760 identical, 0 different**, none missing or extra. Setups **1 of 1
identical**. This run was not compared with an earlier one for the same commit; the bundle count
differs from the earlier runs because `main` and the branch differ.

### Installed file times (silent install of the setup)

Each build job installs its own setup with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-` into a
temporary folder (`Start-Process -Wait`, exit code 0 in both jobs; 1762 files installed in both)
and prints the times of the first twelve files. `LastWriteTimeUtc` values, build A and build B:

| File under the install folder | A | B |
| --- | --- | --- |
| `mrf.exe` | 2026-12-08T03:53:10.4113960Z | 2026-12-08T03:51:31.8822584Z |
| `mrfoundry.exe` | 2026-12-08T03:53:10.6717581Z | 2026-12-08T03:51:32.0392259Z |
| `unins000.exe` | 2026-12-08T03:53:09.9360972Z | 2026-12-08T03:51:31.5707934Z |
| `unins000.dat` | 2026-12-08T03:53:26.4814454Z | 2026-12-08T03:51:42.9814577Z |
| `licenses\THIRD-PARTY-NOTICES.txt` | 2026-12-08T03:53:10.7184636Z | 2026-12-08T03:51:32.0548245Z |

The first twelve files in both runs are the same files in the same order. Sizes are equal in A and
B (for example `mrfoundry.exe` 19834210 bytes, `mrf.exe` 19562030 bytes). The installer log is
528660 bytes in both. The times were not compared with the `notimestamp` flag or with
`SOURCE_DATE_EPOCH`; the TODO(source) on the installed result stays open.

An earlier attempt at this step (run 47978877721) printed nothing because `$LASTEXITCODE` was empty
after the call operator and the step exited silently; run 47980179276 showed the same. The step now
uses `Start-Process`. Those two runs are not measurements.

## Not measured

Other runner images or dates, other Python patch versions, a second run
of either variant, and the effect of `PYTHONHASHSEED` and `SOURCE_DATE_EPOCH` separately (they
were set together).

## Seeded run with `uv_cache.json` left out

Change: `installer/mrfoundry.spec` drops every `*.dist-info/uv_cache.json` from the collected data
files and rewrites each `RECORD` without the row of that file (copies under `build/`, the
installed files are not touched); after `COLLECT` the spec fails the build if a `uv_cache.json` is
left in `dist/mrfoundry/` (`tools/bundle_metadata.py`, unit tests in
`tools/tests/test_bundle_metadata.py`). Not needed at runtime: the file holds uv's own
`timestamp` and `directories.src` for the source directory (see above), Python's
`importlib.metadata` does not read it, and nothing in this repo references it (`grep uv_cache`
over `tools/` and `packages/` before the change: no hit). The uv source was not inspected. A local
`uv sync` creates the file for all 11 workspace packages, so which of them reach the bundle is
decided by PyInstaller's metadata collection, not by uv; TODO(source): why only three did.

Run: [47847856189](https://github.com/mrapp-pl/mrfoundry/actions/runs/47847856189)
(event `workflow_dispatch` with `seeded=true`, branch `fix/bundle-no-uv-cache-json`, commit
`6b25e3b`, 2026-12-07). All three jobs succeeded.

Comparison: 1787 files in both bundles, **1787 identical, 0 different**, none missing or extra.
The bundles are byte-identical. The file count differs from the earlier runs (1883) because
`main` changed in between; the cause was not investigated. One run only: it shows that this
build was reproducible, not how often it is.

## Inno Setup installer

Change: each build job of `build-reproducibility.yml` also builds the setup `.exe` from its own
bundle (same `ISCC /Q /DAppVersion=...` call as `build-windows.yml`, without the signing
options; Inno Setup pinned with `INNOSETUP_VERSION` 6.7.1, same install step), and the compare job
compares the two setups with `tools/compare_bundles.py` (artifact `setup-comparison`). Both
runs below are `workflow_dispatch` with `seeded=true`, branch `ci/installer-reproducibility`.

Run 1: [47887035343](https://github.com/mrapp-pl/mrfoundry/actions/runs/47887035343), installer
script unchanged. The bundles were identical (1759 of 1759 files). The setups **differ**:
158,913,213 bytes (A) against 158,913,524 bytes (B), so no byte-wise comparison was possible
(SHA-256 `a1407856...` and `6b2f38e3...`). Cause: not isolated; the sizes differ by 311 bytes.
The Inno Setup documentation for the `[Files]` section flag `notimestamp` says it "prevents the
file from being stored with a timestamp" and is meant "to help make builds reproducible"
([[Files] section](https://jrsoftware.org/ishelp/topic_filessection.htm); added in 6.6.1 per the
[release notes](https://jrsoftware.org/files/is6-whatsnew.htm)), which is consistent with stored
file timestamps, but run 1 does not prove it.

Run 2: [47888746700](https://github.com/mrapp-pl/mrfoundry/actions/runs/47888746700), commit
`f692fa3`, with `notimestamp` added to the `Flags` of the one `[Files]` entry in
`installer/mrfoundry.iss`. Result: **the two setups are identical** (1 of 1 files identical).
The only difference between the runs is this flag (and the later commit), so the flag removes the
difference. Effect of the flag, from the same documentation page: files are stored without a
timestamp. The documentation does not say which timestamp the installed files get; the installed
result was not inspected here (TODO(source)). The `SOURCE_DATE_EPOCH` variable is not documented for Inno Setup on the pages
read (TODO(source): whether ISCC reads it). One pair of runs only; the unseeded variant was not
run for the installer.
