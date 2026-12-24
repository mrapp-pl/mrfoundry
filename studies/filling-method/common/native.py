"""Compile the C++ file of a prototype and load it with ctypes."""

from __future__ import annotations

import ctypes
import hashlib
import os
import subprocess
from pathlib import Path

FLAGS = ["-O3", "-std=c++20", "-march=native", "-fopenmp", "-shared", "-fPIC", "-Wall", "-Wextra"]


def load(source: Path, *extra_flags: str) -> ctypes.CDLL:
    """The shared library of ``source``, compiled when the file or the flags have changed.

    No -ffast-math: results must not depend on how the compiler reorders sums.
    """
    flags = [*FLAGS, *extra_flags]
    key = hashlib.sha256(source.read_bytes() + repr(flags).encode()).hexdigest()[:16]
    build = source.parent / "_build"
    build.mkdir(exist_ok=True)
    target = build / f"{source.stem}-{key}.so"
    if not target.exists():
        temporary = target.with_suffix(f".{os.getpid()}.tmp")
        subprocess.run(["g++", *flags, str(source), "-o", str(temporary)], check=True)
        temporary.replace(target)
    return ctypes.CDLL(str(target))
