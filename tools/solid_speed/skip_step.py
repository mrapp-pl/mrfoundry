"""Leaving out blocks of cells in which nothing happens: prototype (c) of the speed study.

``skip_step.cpp`` is the conduction step with the operations of the native step, in blocks of 8
cells an edge. A block that need not be computed is left out. There are two exact rules and two
that are not exact.

What the exact rule rests on
----------------------------

A step of length ``dt`` computes, for a cell P with its up to six face neighbors N::

    H' = fl(H + fl(c * q)),   c = fl(dt / V),   T' = T(H')

where the heat rate ``q`` is a fixed sequence of rounded operations on the temperatures of P and
the N alone. Material, contact resistance and the conditions of the outer faces do not change in
a run. So ``H'`` is a function of ``H``, ``dt`` and the bits of these seven temperatures.

**Rule "unchanged".** Let a step from state S to S' change no bit of H and T in a block, and no bit
of T in its layer of face neighbors. Then the next step changes nothing in the block if it is **not
longer** than that one.

*Equal length.* ``q`` has the same operands, so the same bits, and so has ``H``. The step gives
again ``H' = H``, and T(H') has the same bits as before.

*Shorter.* ``fl(H + fl(c * q)) == H`` is known. For ``0 < c2 <= c`` the product ``fl(c2 * q)`` lies
between 0 and ``fl(c * q)``, because rounding to nearest is monotonic; for the same reason the sum
lies between ``H`` and ``H``. So the shorter last step of a run needs no special case.

*Longer.* False in general: ``c * q`` can be below half a unit in the last place of H and
``c2 * q`` above it. Everything is computed then.

Three points need care:

* *First step.* The given initial T need not have the bits of T(H) computed back. The first step
  then changes T, the flags say so, and the second step is computed. The same holds where two
  materials start at one temperature whose T(H) differ in the last bit: a real, tiny flow starts
  there, and it is computed like any other.
* *Faces between materials* need nothing: the resistance is constant, and T of both cells counts.
* *Outer faces.* An unchanged cell can still pass heat through an outer face, less than its
  enthalpy can show. ``advance`` returns this heat, so the sum over the outer faces is always taken
  over all of them, in the order of the native step.

A layer has to be watched for T only: H of a neighbor does not enter (a freezing cell on a plateau).

**Rule "uniform".** T has the same bits in the block and its layer, and an outer face there has
this temperature too. Then each ``q`` is a sum of ``K * 0``, so ``H' = H`` and ``T' = T(H)``. This
looks at ``old`` alone. It remembers nothing, so no caller can break it, and it holds in the first
step and for any ``dt``. It finds the sand that no bit of the warmth has reached, not a steady
state.

What a step has to assume about its arrays
------------------------------------------

``UpdateStep.advance`` promises neither that ``old`` is what the last call wrote nor anything about
``new``. The rule "unchanged" needs more:

* to leave out the *computation*: ``old`` holds what the last call wrote into its ``new``. The
  solver does that. Here the address is compared, which shows another array, but not altered
  values. That a caller altered them cannot be seen without reading and comparing them.
* to leave out the *writing* too (``Write.NOTHING``): besides, ``new`` still holds the ``old`` of
  the last call. True after the swap of the solver, but the contract says that ``new`` may hold
  anything.

So copying the block (``Write.COPY``) is safe for any ``new``, and only the rule "uniform" is safe
for any ``old`` as well.

The rules that are not exact
----------------------------

A block sleeps until a cell in a layer beside it has left the initial temperature by more than a
tolerance; then it is computed to the end of the run. All blocks warmer than the coldest one are
awake from the start, as are those with an outer face at another temperature.

* **closed**: no heat passes a face between a sleeping block and one that is awake. What one cell
  gives the other gets, as before, so the balance closes to rounding. This is a box around the
  metal that grows by blocks, with an adiabatic side.
* **account**: that heat passes and is added to the enthalpy of the sleeping cell, whose temperature
  is only computed when the block wakes. The balance closes too, but H and T of these cells do not
  belong together until then.

The maximum principle holds for "closed": it only sets conductances to zero, which lowers the sum
in the step limit. For "account" a sleeping cell only takes heat, at its initial temperature;
the bound is not proven for the moment of waking.

Everything here is a prototype: the C++ file checks no inputs, and the tolerance rules take the
coldest first cell of a block as the initial temperature, which needs a domain without holes.
"""

from __future__ import annotations

import ctypes
import subprocess
import tempfile
from enum import IntEnum
from functools import cache
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from mrfoundry.solid import ConductionProblem, ThermalState

SOURCE = Path(__file__).with_name("skip_step.cpp")
BLOCK = 8
"""Edge of a block in cells, as in the C++ file."""


class Rule(IntEnum):
    """Which blocks are left out (module docstring)."""

    ALL = 0
    """None: every block is computed."""
    UNCHANGED = 1
    UNIFORM = 2
    CLOSED = 3
    ACCOUNT = 4


class Write(IntEnum):
    """What is written into ``new`` for a block that is left out."""

    NOTHING = 0
    COPY = 1


@cache
def library() -> ctypes.CDLL:
    """Compile and load the C++ file, once in a process."""
    folder = Path(tempfile.mkdtemp(prefix="skip_step_"))
    target = folder / "skip_step.so"
    options = ["-O3", "-std=c++20", "-ffp-contract=off", "-pthread", "-shared", "-fPIC"]
    subprocess.run(["g++", *options, str(SOURCE), "-o", str(target)], check=True)
    loaded = ctypes.CDLL(str(target))
    pointer, integer, real = ctypes.c_void_p, ctypes.c_int64, ctypes.c_double
    loaded.skip_new.restype = pointer
    loaded.skip_new.argtypes = [
        *(pointer, pointer, pointer, integer, pointer, pointer, integer),
        *(integer, pointer, integer, pointer),
    ]
    loaded.skip_delete.argtypes = [pointer]
    loaded.skip_awake.restype = pointer
    loaded.skip_awake.argtypes = [pointer]
    loaded.skip_advance.restype = real
    loaded.skip_advance.argtypes = [
        *(pointer, integer, real, integer, integer),
        *(pointer, pointer, pointer, pointer, real, pointer),
    ]
    return loaded


class SkipStep:
    """An ``UpdateStep`` that leaves out blocks and counts what it computes."""

    def __init__(
        self,
        problem: ConductionProblem,
        *,
        rule: Rule = Rule.UNCHANGED,
        tolerance_k: float = 0.0,
        write: Write = Write.COPY,
        threads: int = 1,
    ) -> None:
        self.name = f"skip_step.SkipStep {rule.name} {tolerance_k:g} K {write.name}"
        self._rule, self._tolerance_k = rule, tolerance_k
        self._write, self._threads = write, threads
        self.shape = problem.shape
        self.computed: list[int] = []
        """Cells computed in each step."""
        self.copied: list[int] = []
        """Cells copied in each step."""
        curves: list[NDArray[np.float64]] = []
        for number, table in problem.enthalpy_tables.items():
            conductivity = problem.conductivity_tables[number]
            sizes = [number, table.node_temperature_k.size, conductivity.temperature_k.size]
            curves += [
                np.array([*sizes, table.enthalpy_rounding_j_per_m3], dtype=np.float64),
                table.node_temperature_k,
                table.node_enthalpy_j_per_m3,
                table._linear_j_per_m3,
                table._quadratic_j_per_m3,
                conductivity.temperature_k,
                conductivity.conductivity_w_per_m_k,
            ]
        groups = [
            (float(f.axis), f.temperature_k, f.resistance_m2_k_per_w) for f in problem.outer_faces
        ]
        faces = [
            np.stack([f.cells, np.full(f.cells.size, i)], axis=1).astype(np.int64)
            for i, f in enumerate(problem.outer_faces)
        ]
        # In names, so that they live until the call is over.
        shape = np.array(problem.shape, dtype=np.int64)
        ids = np.ascontiguousarray(problem.material_ids)
        spacing_m = np.array(problem.spacing_m)
        curve_values = np.concatenate(curves).astype(np.float64)
        contact = np.ascontiguousarray(problem.contact_resistance_m2_k_per_w, dtype=np.float64)
        group_values = np.array(groups, dtype=np.float64).reshape(-1)
        face_values = np.concatenate([np.empty((0, 2), dtype=np.int64), *faces])
        self._step = library().skip_new(
            shape.ctypes.data,
            ids.ctypes.data,
            spacing_m.ctypes.data,
            len(problem.enthalpy_tables),
            curve_values.ctypes.data,
            contact.ctypes.data,
            contact.shape[0],
            len(groups),
            group_values.ctypes.data,
            face_values.shape[0],
            face_values.ctypes.data,
        )

    def __del__(self) -> None:
        if getattr(self, "_step", None):
            library().skip_delete(self._step)
            self._step = None

    def awake(self) -> NDArray[np.bool_]:
        """The blocks that the last step computed; for the rules with a tolerance, the next one."""
        blocks = [-(-n // BLOCK) for n in self.shape]
        address = library().skip_awake(self._step)
        flags = (ctypes.c_uint8 * int(np.prod(blocks))).from_address(address)
        return np.array(np.frombuffer(flags, dtype=np.uint8).reshape(blocks) != 0)

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See :meth:`mrfoundry.solid.update_step.UpdateStep.advance`."""
        counts = np.zeros(2, dtype=np.int64)
        heat_j: float = library().skip_advance(
            self._step,
            int(self._rule),
            self._tolerance_k,
            int(self._write),
            self._threads,
            old.enthalpy_j_per_m3.ctypes.data,
            old.temperature_k.ctypes.data,
            new.enthalpy_j_per_m3.ctypes.data,
            new.temperature_k.ctypes.data,
            time_step_s,
            counts.ctypes.data,
        )
        if not np.isfinite(heat_j):
            raise ValueError("an enthalpy left the table of its material")
        self.computed.append(int(counts[0]))
        self.copied.append(int(counts[1]))
        return heat_j
