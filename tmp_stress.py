"""Temporary (PR #3393): short threads that solve linear programs, with and without the option."""

import faulthandler
import sys
import threading
import time
import warnings

import numpy as np
from PySide6.QtCore import QThread
from scipy.optimize import linprog

faulthandler.enable()
warnings.simplefilter("ignore")
variant, kind, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
options = {"threads": 1} if variant == "one-thread" else {}
rng = np.random.default_rng(0)
a = rng.normal(size=(30, 4))


def work() -> None:
    for _ in range(5):
        r = linprog(
            [0, 0, 0, -1.0], A_ub=a, b_ub=np.ones(30), bounds=[(-1, 1)] * 4, method="highs",
            options=dict(options),
        )
        assert r.status == 0, r


class Worker(QThread):
    def run(self) -> None:
        work()


start = time.perf_counter()
for _ in range(count):
    if kind == "qthread":
        w = Worker()
        w.start()
        w.wait()
    else:
        t = threading.Thread(target=work)
        t.start()
        t.join()
time.sleep(1.0)
print("DONE", variant, kind, count, round(time.perf_counter() - start, 1), "s", flush=True)
