"""Temporary (#2790): repeat the hang case of the smoke test; a line per round to a heartbeat file."""

import faulthandler
import importlib
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "packages/mrf-app/tests"))

if __name__ == "__main__":
    from mrfoundry.app import child_jobs, main_window, smoke_test  # noqa: F401 - loads Qt and VTK

    jobs = importlib.import_module("smoke_test_jobs")
    heartbeat, seconds = Path(sys.argv[1]), float(sys.argv[2])
    end_s = time.perf_counter() + seconds
    rounds, bad = 0, 0
    while time.perf_counter() < end_s:
        heartbeat.write_text(str(rounds))
        faulthandler.dump_traceback_later(20.0, exit=False)
        start_s = time.perf_counter()
        job = child_jobs.ChildJob(jobs.hang, (), lambda value: value)
        try:
            smoke_test._run_child_job(job, "first", time.perf_counter() + 2.0 + rounds % 7 * 0.1)
            print("NO ERROR RAISED", flush=True)
            bad += 1
        except RuntimeError as error:
            took_s = time.perf_counter() - start_s
            if took_s > 8.0 or "in time" not in str(error):
                print(f"BAD ROUND {rounds}: {took_s:.1f} s, {error}", flush=True)
                bad += 1
        faulthandler.cancel_dump_traceback_later()
        rounds += 1
    print(f"rounds {rounds}, bad {bad}", flush=True)
