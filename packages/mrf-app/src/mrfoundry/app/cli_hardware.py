"""``mrf hardware``: print the processor, memory and OpenCL devices this computer reports.

Usage::

    mrf hardware [--json]

The command runs :func:`mrfoundry.app.hardware.detect_hardware` and prints its result, so a
user or support can see what the program detected. The text form gives the logical and physical
cores (and on Windows the processor groups and the cores per efficiency class), the total and
available memory and the commit limit, and every OpenCL device with its name, vendor, type,
global memory, largest allocation, compute units and double precision (``cl_khr_fp64``)
support. Sizes are printed in GiB, as the app's other memory texts are, followed by the exact
byte count. A value the operating system does not report is ``not reported``. Without an OpenCL
library, or with one that reports no device, the text says ``no OpenCL devices``. The
whitespace of a device name or vendor (a driver string) is collapsed to single spaces, so
every field keeps its own line; the JSON keeps the strings as the driver reports them. The
result's notes (calls that failed) follow as ``note:`` lines; they are part of the result, so
they go to stdout with it.

``--json`` prints the same result as one JSON object on stdout and nothing else: the field names
of the dataclasses of :mod:`mrfoundry.app.hardware`, sizes in bytes, ``null`` for a value that
is not reported, and an empty ``opencl_devices`` list without devices.

:func:`detect_hardware` never raises, so the command always exits with code 0. ``cli.py``
registers the command. The module imports neither Qt nor VTK.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from typing import Final, TextIO

from mrfoundry.app.cli_args import EXIT_OK
from mrfoundry.app.hardware import HardwareInfo, OpenCLDevice, detect_hardware

__all__ = ["EXIT_OK", "add_hardware_parser", "hardware_json", "hardware_text", "run_hardware"]

NOT_REPORTED: Final = "not reported"
NO_DEVICES: Final = "no OpenCL devices"

_BYTES_PER_GIB: Final = 1024**3
"""Bytes in one GiB, as ``hot_spot_cost.BYTES_PER_GIB`` (a test checks that they agree).

Not imported from there: ``hot_spot_cost`` loads the convergence analysis and SciPy, which
``mrf hardware`` does not need.
"""


def add_hardware_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``hardware`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "hardware",
        help="show the processor, memory and OpenCL devices this computer reports",
        description=(
            "Show the processor cores, the physical memory and the OpenCL devices that "
            "mrFOUNDRY detects on this computer. Sizes are in GiB with the exact byte "
            "count. Nothing is changed."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the result as JSON (sizes in bytes) instead of text",
    )
    parser.set_defaults(handler=run_hardware)


def run_hardware(args: argparse.Namespace, out: TextIO, _err: TextIO) -> int:
    """Run ``mrf hardware`` as a ``CommandHandler`` (it writes nothing to stderr).

    ``out`` is ``None`` when the process has no stdout (started with ``>&-``, or under
    ``pythonw``); ``print(file=None)`` then writes nothing, as in the other commands.
    """
    info = detect_hardware()
    print(hardware_json(info) if args.json else hardware_text(info), end="", file=out)
    return EXIT_OK


def hardware_json(info: HardwareInfo) -> str:
    """Return ``info`` as a JSON object (dataclass field names, sizes in bytes) and a newline."""
    return json.dumps(dataclasses.asdict(info), indent=2) + "\n"


def hardware_text(info: HardwareInfo) -> str:
    """Return ``info`` as the lines ``mrf hardware`` prints, each ending with a newline."""
    cpu, memory = info.cpu, info.memory
    lines = [
        f"logical cores: {_count(cpu.logical_cores)}",
        f"physical cores: {_count(cpu.physical_cores)}",
    ]
    if cpu.processor_groups is not None:
        lines.append(f"processor groups: {cpu.processor_groups}")
    for cores in cpu.efficiency_classes or ():
        lines.append(
            f"efficiency class {cores.efficiency_class}: {cores.physical_cores} physical cores, "
            f"{cores.logical_cores} logical cores"
        )
    lines += [
        f"memory total: {_size(memory.total_bytes)}",
        f"memory available: {_size(memory.available_bytes)}",
        f"commit limit: {_size(memory.commit_limit_bytes)}",
    ]
    if not info.opencl_devices:
        lines.append(NO_DEVICES)
    for number, device in enumerate(info.opencl_devices, start=1):
        lines += _device_lines(number, device)
    lines += [f"note: {note}" for note in info.notes]
    return "".join(f"{line}\n" for line in lines)


def _device_lines(number: int, device: OpenCLDevice) -> list[str]:
    return [
        f"OpenCL device {number}: {_one_line(device.name)}",
        f"  vendor: {_one_line(device.vendor)}",
        f"  type: {device.device_type}",
        f"  global memory: {_size(device.global_memory_bytes)}",
        f"  max allocation: {_size(device.max_allocation_bytes)}",
        f"  compute units: {device.compute_units}",
        f"  fp64: {'yes' if device.fp64 else 'no'}",
    ]


def _one_line(text: str) -> str:
    """Join the lines of a driver string, so that every field stays on its own line."""
    return " ".join(text.split())


def _count(value: int | None) -> str:
    return NOT_REPORTED if value is None else str(value)


def _size(size_bytes: int | None) -> str:
    """``12.3 GiB (13207024435 bytes)``: GiB for reading, the exact bytes for support."""
    if size_bytes is None:
        return NOT_REPORTED
    return f"{size_bytes / _BYTES_PER_GIB:.1f} GiB ({size_bytes} bytes)"
