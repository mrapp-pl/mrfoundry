"""Temporary (#2790): the loop of the smoke test with the standard library only."""

import multiprocessing
import sys
import threading
import time
from multiprocessing import spawn


def hang(connection: object) -> None:
    connection.send("model_import")  # type: ignore[attr-defined]
    time.sleep(600.0)


if __name__ == "__main__":
    context = multiprocessing.get_context("spawn")
    if sys.argv[1] == "std-failed-start":
        good = spawn._python_exe
        spawn._python_exe = "missing-program"
        try:
            context.Process(target=hang).start()
        except OSError as error:
            print(type(error).__name__)
        spawn._python_exe = good
    here, there = context.Pipe(duplex=False)
    process = context.Process(target=hang, args=(there,))

    def run() -> None:
        process.start()
        there.close()
        here.recv()
        multiprocessing.connection.wait([here, process.sentinel])

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    never = threading.Event()
    ticks = 0
    end_s = time.perf_counter() + 6.0
    while worker.is_alive() and time.perf_counter() < end_s:
        if sys.argv[1] == "std-sleep":
            time.sleep(0.01)
        elif sys.argv[1] == "std-event":
            never.wait(0.01)
        else:
            worker.join(0.01)
        ticks += 1
    process.kill()
    print("ticks", ticks)
