"""``mrf hardware`` on fake hardware sources: text, JSON, no OpenCL, and the docs section.

The command calls :func:`mrfoundry.app.hardware.detect_hardware` without sources, which reads
:meth:`HardwareSources.this_computer`; the tests replace that with fakes, so no real hardware,
OpenCL library or ``/proc`` file is needed.
"""

from __future__ import annotations

import ctypes
import io
import json
import struct
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import cli, hardware
from mrfoundry.app.cli_hardware import hardware_text
from mrfoundry.app.hardware import HardwareSources

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_DOC = REPO_ROOT / "docs" / "cli.md"
GIB = 1024**3
KIB = 1024

_MEMINFO = "MemTotal: 16777216 kB\nMemAvailable: 8388608 kB\nCommitLimit: 12582912 kB\n"
_CPUINFO = "\n\n".join(
    f"processor\t: {n}\nphysical id\t: 0\ncore id\t\t: {n // 2}" for n in range(8)
)


@dataclass
class FakeDevice:
    name: bytes
    vendor: bytes
    device_type: int
    global_memory_bytes: int
    max_allocation_bytes: int
    compute_units: int
    extensions: bytes


@dataclass
class FakeOpenCL:
    """One OpenCL platform (handle 1) with the given devices (handles 10, 11, ...)."""

    devices: list[FakeDevice] = field(default_factory=list)

    def clGetPlatformIDs(self, entries: Any, ids: Any, count: Any) -> int:
        if ids is not None:
            ids[0] = 1
        count.contents.value = 1
        return 0

    def clGetDeviceIDs(
        self, platform: Any, device_type: Any, entries: Any, ids: Any, count: Any
    ) -> int:
        if not self.devices:
            return -1  # CL_DEVICE_NOT_FOUND
        if ids is not None:
            for index in range(len(self.devices)):
                ids[index] = 10 + index
        count.contents.value = len(self.devices)
        return 0

    def clGetDeviceInfo(self, device: Any, param: Any, size: Any, value: Any, size_ret: Any) -> int:
        fake = self.devices[device.value - 10]
        data = {
            0x1000: struct.pack("<Q", fake.device_type),
            0x1002: struct.pack("<I", fake.compute_units),
            0x1010: struct.pack("<Q", fake.max_allocation_bytes),
            0x101F: struct.pack("<Q", fake.global_memory_bytes),
            0x102B: fake.name + b"\0",
            0x102C: fake.vendor + b"\0",
            0x1030: fake.extensions + b"\0",
        }[param.value]
        if size_ret is not None:
            size_ret.contents.value = len(data)
        if value is not None:
            ctypes.memmove(value, data, len(data))
        return 0


GPU = FakeDevice(
    name=b"Fake GPU",
    vendor=b"Fake Vendor",
    device_type=1 << 2,
    global_memory_bytes=8 * GIB,
    max_allocation_bytes=2 * GIB,
    compute_units=32,
    extensions=b"cl_khr_global_int32_base_atomics cl_khr_fp64",
)
CPU_DEVICE = FakeDevice(
    name=b"Fake CPU",
    vendor=b"Other Vendor",
    device_type=1 << 1,
    global_memory_bytes=16 * GIB,
    max_allocation_bytes=4 * GIB,
    compute_units=8,
    extensions=b"cl_khr_icd",
)


def _no_library() -> Any:
    raise OSError("libOpenCL.so.1: cannot open shared object file")


def _files(contents: dict[str, str]) -> Callable[[str], str]:
    def read_text(path: str) -> str:
        if path not in contents:
            raise FileNotFoundError(path)
        return contents[path]

    return read_text


def _sources(load_opencl: Callable[[], Any], *, meminfo: str = _MEMINFO) -> HardwareSources:
    def sysconf(name: str) -> int:
        raise OSError("not available in this fake")

    return HardwareSources(
        platform="linux",
        cpu_count=lambda: 8,
        read_text=_files({"/proc/meminfo": meminfo, "/proc/cpuinfo": _CPUINFO}),
        sysconf=sysconf,
        load_kernel32=_no_library,
        load_opencl=load_opencl,
    )


def _use(monkeypatch: pytest.MonkeyPatch, sources: HardwareSources) -> None:
    monkeypatch.setattr(hardware.HardwareSources, "this_computer", classmethod(lambda cls: sources))


def _run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    args = cli._parser().parse_args(["hardware", *argv])
    code = int(args.handler(args, out, io.StringIO()))
    return code, out.getvalue()


def test_text_lists_cpu_memory_and_each_device(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _sources(lambda: FakeOpenCL([GPU, CPU_DEVICE])))
    code, text = _run()
    assert code == 0
    assert text == (
        "logical cores: 8\n"
        "physical cores: 4\n"
        "memory total: 16.0 GiB (17179869184 bytes)\n"
        "memory available: 8.0 GiB (8589934592 bytes)\n"
        "commit limit: 12.0 GiB (12884901888 bytes)\n"
        "OpenCL device 1: Fake GPU\n"
        "  vendor: Fake Vendor\n"
        "  type: GPU\n"
        "  global memory: 8.0 GiB (8589934592 bytes)\n"
        "  max allocation: 2.0 GiB (2147483648 bytes)\n"
        "  compute units: 32\n"
        "  fp64: yes\n"
        "OpenCL device 2: Fake CPU\n"
        "  vendor: Other Vendor\n"
        "  type: CPU\n"
        "  global memory: 16.0 GiB (17179869184 bytes)\n"
        "  max allocation: 4.0 GiB (4294967296 bytes)\n"
        "  compute units: 8\n"
        "  fp64: no\n"
    )


def test_json_has_the_dataclass_fields_and_sizes_in_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _sources(lambda: FakeOpenCL([GPU])))
    code, text = _run("--json")
    assert code == 0
    result = json.loads(text)  # stdout holds the JSON and nothing else
    assert result == {
        "cpu": {
            "logical_cores": 8,
            "physical_cores": 4,
            "processor_groups": None,
            "efficiency_classes": None,
        },
        "memory": {
            "total_bytes": 16777216 * KIB,
            "available_bytes": 8388608 * KIB,
            "commit_limit_bytes": 12582912 * KIB,
        },
        "opencl_devices": [
            {
                "name": "Fake GPU",
                "vendor": "Fake Vendor",
                "device_type": "GPU",
                "global_memory_bytes": 8 * GIB,
                "max_allocation_bytes": 2 * GIB,
                "compute_units": 32,
                "fp64": True,
            }
        ],
        "notes": [],
    }


@pytest.mark.parametrize(
    "load_opencl", [_no_library, lambda: FakeOpenCL([])], ids=["no library", "no devices"]
)
def test_without_opencl_devices_it_says_so_and_exits_0(
    monkeypatch: pytest.MonkeyPatch, load_opencl: Callable[[], Any]
) -> None:
    _use(monkeypatch, _sources(load_opencl))
    code, text = _run()
    assert code == 0
    assert "no OpenCL devices\n" in text
    assert "OpenCL device 1" not in text
    code, text = _run("--json")
    assert code == 0
    assert json.loads(text)["opencl_devices"] == []


def test_missing_values_and_notes_are_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _sources(_no_library, meminfo="MemTotal: lots\n"))
    code, text = _run()
    assert code == 0
    assert "memory total: not reported\n" in text
    assert "commit limit: not reported\n" in text
    assert "note: cannot read /proc/meminfo: unexpected MemTotal line: 'MemTotal: lots'\n" in text
    assert json.loads(_run("--json")[1])["notes"] == [
        "cannot read /proc/meminfo: unexpected MemTotal line: 'MemTotal: lots'",
        "cannot read the memory page size: not available in this fake",
    ]


def test_windows_groups_and_efficiency_classes_are_listed() -> None:
    info = hardware.HardwareInfo(
        cpu=hardware.CpuInfo(
            logical_cores=20,
            physical_cores=14,
            processor_groups=1,
            efficiency_classes=(
                hardware.EfficiencyClassCores(0, 8, 8),
                hardware.EfficiencyClassCores(1, 6, 12),
            ),
        ),
        memory=hardware.MemoryInfo(32 * GIB, 20 * GIB, 40 * GIB),
        opencl_devices=(),
        notes=(),
    )
    assert hardware_text(info).splitlines()[:5] == [
        "logical cores: 20",
        "physical cores: 14",
        "processor groups: 1",
        "efficiency class 0: 8 physical cores, 8 logical cores",
        "efficiency class 1: 6 physical cores, 12 logical cores",
    ]


def test_a_multi_line_driver_string_stays_on_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    odd = replace(GPU, name=b"Fake\nGPU  X", vendor=b"Fake\r\nVendor")
    _use(monkeypatch, _sources(lambda: FakeOpenCL([odd])))
    text = _run()[1]
    assert "OpenCL device 1: Fake GPU X\n  vendor: Fake Vendor\n" in text
    assert json.loads(_run("--json")[1])["opencl_devices"][0]["name"] == "Fake\nGPU  X"


def test_main_runs_the_command_with_exit_code_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, _sources(_no_library))
    assert cli.main(["hardware", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["cpu"]["logical_cores"] == 8
    assert captured.err == ""


@pytest.mark.parametrize("argv", [["hardware"], ["hardware", "--json"]])
def test_without_a_stdout_it_exits_0_and_prints_nothing_on_stderr(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Started with ``>&-`` or under ``pythonw``: ``cli.main`` passes ``out=None``."""
    _use(monkeypatch, _sources(lambda: FakeOpenCL([GPU])))
    monkeypatch.setattr(sys, "stdout", None)
    assert cli.main(argv) == cli.EXIT_OK
    assert capsys.readouterr().err == ""


def _help(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("COLUMNS", "80")
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    with pytest.raises(SystemExit):
        cli._parser().parse_args(argv)
    return out.getvalue()


def test_docs_show_the_help_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = CLI_DOC.read_text(encoding="utf-8")
    assert "### `mrf hardware`" in doc
    assert f"$ mrf hardware --help\n{_help(['hardware', '--help'], monkeypatch)}" in doc


def test_docs_list_the_command_in_mrf_help(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = CLI_DOC.read_text(encoding="utf-8")
    assert f"$ mrf --help\n{_help(['--help'], monkeypatch)}" in doc
