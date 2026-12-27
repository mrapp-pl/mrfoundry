"""Temporary (#2790): run workers side by side and dump the native stacks of one that stalls."""

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

MODE, SLOTS, SECONDS, STALL_S = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
END_S = time.monotonic() + SECONDS
FOLDER = Path(tempfile.mkdtemp())
LOCK = threading.Lock()
stalls: list[str] = []
runs = 0


def dump(pid: int, label: str) -> None:
    for extra in (["--locals"], ["--locals"], ["--native"]):
        command = ["uvx", "--from", "py-spy==0.4.1", "py-spy", "dump", *extra, "--pid", str(pid)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
            text = result.stdout + result.stderr
        except subprocess.TimeoutExpired:
            text = "py-spy timed out"
        with LOCK:
            print(f"##### {label} pid {pid} {extra}\n{text}", flush=True)


def tree(pid: int) -> list[int]:
    if os.name != "nt":
        return [pid]
    query = f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | % ProcessId"
    text = subprocess.run(["pwsh", "-c", query], capture_output=True, text=True, check=False).stdout
    found = [pid]
    for child in text.split():
        found += tree(int(child))
    return found


def slot(number: int) -> None:
    global runs
    beat = FOLDER / f"beat{number}"
    while time.monotonic() < END_S and len(stalls) < 1000:
        beat.write_text("start")
        if MODE.startswith("std"):
            command = [sys.executable, "diag/std.py", MODE]
        elif MODE == "bare":
            left_s = max(END_S - time.monotonic(), 1.0)
            command = [sys.executable, "diag/worker.py", str(beat), str(left_s)]
        else:
            test = "packages/mrf-app/tests/test_smoke_test_child_process.py"
            command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test]
            command += ["-k", "hangs" if MODE == "hangs" else "cannot_start or hangs", f"--basetemp={FOLDER / f'base{number}'}"]
        out = FOLDER / f"out{number}.txt"
        with out.open("w") as stream:
            process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT)
            while process.poll() is None:
                time.sleep(1.0)
                if time.time() - beat.stat().st_mtime > STALL_S:
                    stalls.append(f"slot {number}")
                    for pid in tree(process.pid) if len(stalls) <= 2 else []:
                        dump(pid, f"STALL slot {number}")
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], check=False)
                    else:
                        process.kill()
                    process.wait()
        runs += 1
        text = out.read_text(errors="replace")
        if MODE == "bare" or process.returncode != 0:
            with LOCK:
                print(f"--- slot {number} exit {process.returncode}\n{text[-6000:]}", flush=True)


threads = [threading.Thread(target=slot, args=(n,)) for n in range(SLOTS)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
print(f"RESULT mode {MODE}: {runs} process runs, stalls {stalls}", flush=True)
