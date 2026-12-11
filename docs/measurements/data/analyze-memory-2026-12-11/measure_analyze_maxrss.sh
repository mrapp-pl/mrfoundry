#!/usr/bin/env bash
# Max RSS of `mrf analyze` alone, one fresh process per run (Linux).
#
# For every edge size the project is rebuilt from scratch with `_build_project` of
# tools/bench_project_io.py (STL of a T0 sphere, 200 mm bounding box, `mrf import`), so
# each run analyzes a project with no stored field. `mrf analyze` is then started by a
# minimal system Python and its max RSS is read with os.wait4 (ru_maxrss, KiB on Linux).
# The parent holds only a few MiB, so the value is the peak of `mrf analyze` itself.
#
# Usage, from the repository root:
#   bash docs/measurements/data/analyze-memory-2026-12-11/measure_analyze_maxrss.sh \
#       [repeats] [edge ...]
# Output: one JSON line per run on stdout.
set -euo pipefail

repeats="${1:-3}"
shift || true
edges=("$@")
if [ "${#edges[@]}" -eq 0 ]; then
    edges=(128 192 256 320 384)
fi

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT

for edge in "${edges[@]}"; do
    for run in $(seq 1 "$repeats"); do
        dir="$scratch/e${edge}_r${run}"
        mkdir -p "$dir"
        uv run --quiet python -c "
import sys
from pathlib import Path
sys.path.insert(0, 'tools')
import bench_project_io as b
b._build_project(Path(sys.argv[1]), int(sys.argv[2]), 'sphere')
" "$dir" "$edge"
        spacing_mm="$(python3 -I -c "import sys; print(200.0 / int(sys.argv[1]))" "$edge")"
        python3 -I -c "
import json, os, subprocess, sys, time
edge, run, spacing, project, mrf = sys.argv[1:6]
t0 = time.perf_counter()
proc = subprocess.Popen([mrf, 'analyze', project, '--spacing-mm', spacing],
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
_pid, status, usage = os.wait4(proc.pid, 0)
seconds = time.perf_counter() - t0
err = proc.stderr.read().decode()[-300:]
print(json.dumps({'edge_voxels': int(edge), 'run': int(run), 'spacing_mm': float(spacing),
                  'exit_code': os.waitstatus_to_exitcode(status), 'seconds': seconds,
                  'max_rss_bytes': usage.ru_maxrss * 1024, 'stderr': err}))
" "$edge" "$run" "$spacing_mm" "$dir/model.mrcast" "$PWD/.venv/bin/mrf"
        rm -rf "$dir"
    done
done
