"""Tests of mrfoundry.app.hardware: CPU, memory and OpenCL detection with faked system calls."""

import ctypes
import importlib.util
import os
import struct
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import pytest

from mrfoundry.app import hardware
from mrfoundry.app.hardware import (
    CpuInfo,
    EfficiencyClassCores,
    HardwareSources,
    MemoryInfo,
    OpenCLDevice,
    detect_hardware,
    device_type_name,
    parse_cpuinfo_physical_cores,
    parse_logical_processor_information,
    parse_meminfo,
)

GIB = 1024**3

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


def _missing(*_args: object) -> Any:
    raise OSError("not available in this fake")


def _sources(**changes: Any) -> HardwareSources:
    """Linux sources with only ``/proc/meminfo``, changed by ``changes``."""
    base = HardwareSources(
        platform="linux",
        cpu_count=lambda: 8,
        read_text=_files({"/proc/meminfo": "MemTotal: 1000 kB\n"}),
        sysconf=_missing,
        load_kernel32=_missing,
        load_opencl=_missing,
    )
    return replace(base, **changes)


def _files(contents: dict[str, str]) -> Callable[[str], str]:
    def read_text(path: str) -> str:
        if path not in contents:
            raise FileNotFoundError(path)
        return contents[path]

    return read_text


# Windows SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX records, built as winnt.h lays them out.


def _core_record(efficiency_class: int, *masks: int, pointer_size: int = 8) -> bytes:
    """A PROCESSOR_RELATIONSHIP record with one GROUP_AFFINITY per mask (group 0, 1, ...)."""
    smt = sum(mask.bit_count() for mask in masks) > 1
    # Flags, EfficiencyClass, Reserved[20], GroupCount: 24 bytes, so the GROUP_AFFINITY array
    # starts at offset 32 of the record (8-byte header + 24), already aligned.
    body = struct.pack("<BB20xH", 1 if smt else 0, efficiency_class, len(masks))
    for group, mask in enumerate(masks):
        body += mask.to_bytes(pointer_size, "little") + struct.pack("<H6x", group)
    return struct.pack("<II", 0, 8 + len(body)) + body


def _group_record(active_groups: int) -> bytes:
    body = struct.pack("<HH20x", active_groups, active_groups) + b"\0" * 48 * active_groups
    return struct.pack("<II", 4, 8 + len(body)) + body


def _cache_record() -> bytes:
    body = b"\0" * 40
    return struct.pack("<II", 2, 8 + len(body)) + body


def _hybrid_buffer() -> bytes:
    """4 performance cores with two threads each, 8 efficiency cores, one processor group."""
    records = [_group_record(1)]
    records += [_core_record(1, 0b11 << (2 * i)) for i in range(4)]
    records += [_core_record(0, 1 << (8 + i)) for i in range(8)]
    records.append(_cache_record())
    return b"".join(records)


class FakeKernel32:
    """kernel32 with GetLogicalProcessorInformationEx and GlobalMemoryStatusEx."""

    def __init__(self, buffer: bytes, *, memory_ok: bool = True) -> None:
        self.buffer = buffer
        self.memory_ok = memory_ok
        self.relations: list[int] = []

    def GetLogicalProcessorInformationEx(self, relation: int, buffer: Any, length: Any) -> int:
        self.relations.append(relation)
        if buffer is None:
            length.contents.value = len(self.buffer)
            return 0
        assert length.contents.value >= len(self.buffer)
        ctypes.memmove(buffer, self.buffer, len(self.buffer))
        length.contents.value = len(self.buffer)
        return 1

    def GlobalMemoryStatusEx(self, status: Any) -> int:
        if not self.memory_ok:
            return 0
        assert status.contents.dwLength == ctypes.sizeof(status.contents)
        status.contents.ullTotalPhys = 32 * GIB
        status.contents.ullAvailPhys = 20 * GIB
        status.contents.ullTotalPageFile = 40 * GIB
        return 1


@dataclass
class FakeDevice:
    name: bytes = b"Fake GPU"
    vendor: bytes = b"Fake Vendor"
    device_type: int = 1 << 2
    global_memory_bytes: int = 8 * GIB
    max_allocation_bytes: int = 2 * GIB
    compute_units: int = 32
    extensions: bytes = b"cl_khr_global_int32_base_atomics cl_khr_fp64"
    failing_param: int | None = None


@dataclass
class FakeOpenCL:
    """An OpenCL library: platform handle -> device handles, device handle -> properties."""

    platforms: dict[int, list[int]] = field(default_factory=dict)
    devices: dict[int, FakeDevice] = field(default_factory=dict)
    platform_error: int = 0
    device_errors: dict[int, int] = field(default_factory=dict)

    def clGetPlatformIDs(self, entries: Any, ids: Any, count: Any) -> int:
        if self.platform_error:
            return self.platform_error
        handles = list(self.platforms)
        if ids is not None:
            for index, handle in enumerate(handles[: entries.value]):
                ids[index] = handle
        count.contents.value = len(handles)
        return 0

    def clGetDeviceIDs(
        self, platform: Any, device_type: Any, entries: Any, ids: Any, count: Any
    ) -> int:
        assert device_type.value == 0xFFFFFFFF
        if platform.value in self.device_errors:
            return self.device_errors[platform.value]
        handles = self.platforms[platform.value]
        if not handles:
            return -1  # CL_DEVICE_NOT_FOUND
        if ids is not None:
            for index, handle in enumerate(handles[: entries.value]):
                ids[index] = handle
        count.contents.value = len(handles)
        return 0

    def clGetDeviceInfo(self, device: Any, param: Any, size: Any, value: Any, size_ret: Any) -> int:
        fake = self.devices[device.value]
        if param.value == fake.failing_param:
            return -30  # CL_INVALID_VALUE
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
            assert size.value >= len(data)
            ctypes.memmove(value, data, len(data))
        return 0


def _opencl(library: object) -> Callable[[], object]:
    return lambda: library


# ---------------------------------------------------------------------------
# Windows processor topology
# ---------------------------------------------------------------------------


def test_a_hybrid_processor_buffer_gives_cores_groups_and_efficiency_classes() -> None:
    physical, groups, classes = parse_logical_processor_information(
        _hybrid_buffer(), pointer_size_bytes=8
    )
    assert physical == 12
    assert groups == 1
    assert classes == (EfficiencyClassCores(0, 8, 8), EfficiencyClassCores(1, 4, 8))


def test_a_32_bit_process_reads_the_shorter_affinity_masks() -> None:
    buffer = _core_record(0, 0b11, pointer_size=4) + _core_record(0, 0b1100, pointer_size=4)
    assert len(_core_record(0, 1, pointer_size=4)) == 44  # 8 + 24 + one 12-byte GROUP_AFFINITY
    assert parse_logical_processor_information(buffer, pointer_size_bytes=4) == (
        2,
        None,
        (EfficiencyClassCores(0, 2, 4),),
    )


def test_the_records_match_the_x64_layout_of_winnt_h() -> None:
    assert len(_core_record(0, 1)) == 48  # 8 + 24 + one 16-byte GROUP_AFFINITY


def test_a_core_spanning_two_groups_counts_the_threads_of_both_masks() -> None:
    # The second mask is read after a 16-byte GROUP_AFFINITY: this pins the mask offset
    # and the GROUP_AFFINITY size (a shifted read would see the Group word or padding).
    buffer = _core_record(2, 0b1, 0b1 << 63) + _core_record(2, 0x0F, 0xF0)
    assert parse_logical_processor_information(buffer, pointer_size_bytes=8) == (
        2,
        None,
        (EfficiencyClassCores(2, 2, 10),),
    )


def test_a_buffer_without_core_records_reports_no_physical_cores() -> None:
    assert parse_logical_processor_information(_group_record(2), pointer_size_bytes=8) == (
        None,
        2,
        (),
    )


@pytest.mark.parametrize(
    "buffer",
    [
        struct.pack("<II", 0, 0),  # a zero size would loop forever
        struct.pack("<II", 0, 64),  # the size runs past the end
        b"\0\0\0",  # a truncated header
    ],
)
def test_a_malformed_buffer_raises_value_error(buffer: bytes) -> None:
    with pytest.raises(ValueError, match=r"truncated|bad record size"):
        parse_logical_processor_information(buffer, pointer_size_bytes=8)


def test_windows_reads_the_topology_and_memory_from_kernel32() -> None:
    kernel32 = FakeKernel32(_hybrid_buffer())
    info = detect_hardware(
        _sources(platform="win32", cpu_count=lambda: 16, load_kernel32=lambda: kernel32)
    )
    assert info.cpu == CpuInfo(
        logical_cores=16,
        physical_cores=12,
        processor_groups=1,
        efficiency_classes=(EfficiencyClassCores(0, 8, 8), EfficiencyClassCores(1, 4, 8)),
    )
    assert info.memory == MemoryInfo(32 * GIB, 20 * GIB, 40 * GIB)
    assert info.notes == ()
    assert kernel32.relations == [0xFFFF, 0xFFFF]  # RelationAll: size query, then the data


def test_windows_failing_calls_become_notes_not_exceptions() -> None:
    kernel32 = FakeKernel32(b"", memory_ok=False)
    info = detect_hardware(_sources(platform="win32", load_kernel32=lambda: kernel32))
    assert info.cpu == CpuInfo(8, None, None, None)
    assert info.memory == MemoryInfo(None, None, None)
    assert len(info.notes) == 2
    assert "GetLogicalProcessorInformationEx" in info.notes[0]
    assert "GlobalMemoryStatusEx" in info.notes[1]


def test_windows_without_kernel32_gives_none_fields() -> None:
    info = detect_hardware(_sources(platform="win32"))
    assert info.cpu == CpuInfo(8, None, None, None)
    assert info.memory == MemoryInfo(None, None, None)
    assert len(info.notes) == 2


# ---------------------------------------------------------------------------
# Linux and other systems
# ---------------------------------------------------------------------------

_MEMINFO = """MemTotal:       16384000 kB
MemFree:         1000000 kB
MemAvailable:    8192000 kB
Buffers:          100000 kB
CommitLimit:    12288000 kB
Committed_AS:    9000000 kB
HugePages_Total:       0
"""

_CPUINFO_SMT = "".join(
    f"processor\t: {cpu}\nmodel name\t: Fake\nphysical id\t: 0\ncore id\t\t: {cpu // 2}\n\n"
    for cpu in range(4)
)


def test_meminfo_sizes_are_converted_from_kib_to_bytes() -> None:
    assert parse_meminfo(_MEMINFO) == MemoryInfo(16384000 * 1024, 8192000 * 1024, 12288000 * 1024)


def test_a_meminfo_field_the_kernel_does_not_write_is_none() -> None:
    assert parse_meminfo("MemTotal: 1000 kB\n") == MemoryInfo(1024000, None, None)


def test_a_meminfo_field_without_kb_raises() -> None:
    with pytest.raises(ValueError, match="MemTotal"):
        parse_meminfo("MemTotal: 1000\n")


def test_cpuinfo_counts_distinct_cores_of_each_package() -> None:
    assert parse_cpuinfo_physical_cores(_CPUINFO_SMT) == 2
    two_packages = _CPUINFO_SMT + _CPUINFO_SMT.replace("physical id\t: 0", "physical id\t: 1")
    assert parse_cpuinfo_physical_cores(two_packages) == 4


def test_cpuinfo_without_core_ids_gives_none() -> None:
    arm = "processor\t: 0\nBogoMIPS\t: 50.00\n\nprocessor\t: 1\nBogoMIPS\t: 50.00\n"
    assert parse_cpuinfo_physical_cores(arm) is None
    assert parse_cpuinfo_physical_cores("") is None


def test_linux_reads_proc_cpuinfo_and_meminfo() -> None:
    files = _files({"/proc/cpuinfo": _CPUINFO_SMT, "/proc/meminfo": _MEMINFO})
    info = detect_hardware(_sources(cpu_count=lambda: 4, read_text=files))
    assert info.cpu == CpuInfo(4, 2, None, None)
    assert info.memory == MemoryInfo(16384000 * 1024, 8192000 * 1024, 12288000 * 1024)
    assert info.opencl_devices == ()
    assert info.notes == ()


def test_a_broken_meminfo_is_a_note_and_falls_back_to_sysconf() -> None:
    files = _files({"/proc/meminfo": "MemTotal: lots\n"})
    pages = {"SC_PAGE_SIZE": 4096, "SC_PHYS_PAGES": 1000, "SC_AVPHYS_PAGES": 250}
    info = detect_hardware(_sources(read_text=files, sysconf=pages.__getitem__))
    assert info.memory == MemoryInfo(4096000, 1024000, None)
    assert len(info.notes) == 1
    assert "/proc/meminfo" in info.notes[0]


def test_without_proc_the_memory_comes_from_sysconf() -> None:
    def sysconf(name: str) -> int:
        if name == "SC_AVPHYS_PAGES":
            raise ValueError("unrecognized configuration name")  # as on macOS
        return {"SC_PAGE_SIZE": 16384, "SC_PHYS_PAGES": 2048}[name]

    info = detect_hardware(_sources(platform="darwin", read_text=_missing, sysconf=sysconf))
    assert info.cpu == CpuInfo(8, None, None, None)
    assert info.memory == MemoryInfo(16384 * 2048, None, None)
    assert info.notes == ()


def test_without_proc_or_sysconf_the_memory_is_none_with_a_note() -> None:
    info = detect_hardware(_sources(platform="darwin", read_text=_missing))
    assert info.memory == MemoryInfo(None, None, None)
    assert len(info.notes) == 1
    assert "page size" in info.notes[0]


def test_a_failing_cpu_count_is_a_note() -> None:
    def cpu_count() -> int | None:
        raise RuntimeError("boom")

    info = detect_hardware(_sources(cpu_count=cpu_count))
    assert info.cpu.logical_cores is None
    assert any("logical processors" in note for note in info.notes)


# ---------------------------------------------------------------------------
# OpenCL
# ---------------------------------------------------------------------------


def test_a_missing_opencl_library_gives_no_devices_and_no_note() -> None:
    info = detect_hardware(_sources())
    assert info.opencl_devices == ()
    assert info.notes == ()


@pytest.mark.parametrize("library", [FakeOpenCL(), FakeOpenCL(platform_error=-1001)])
def test_an_opencl_library_without_platforms_gives_no_devices(library: FakeOpenCL) -> None:
    info = detect_hardware(_sources(load_opencl=_opencl(library)))
    assert info.opencl_devices == ()
    assert info.notes == ()


def test_opencl_devices_are_listed_with_their_properties() -> None:
    cpu = FakeDevice(
        name=b"  Fake CPU  ",
        vendor=b"Other",
        device_type=(1 << 1) | (1 << 0),
        global_memory_bytes=16 * GIB,
        max_allocation_bytes=4 * GIB,
        compute_units=8,
        extensions=b"cl_khr_fp16 cl_khr_fp64_extra",
    )
    library = FakeOpenCL(
        platforms={0x1000_0000_0001: [0x2000_0000_0001], 0x1000_0000_0002: [0x2000_0000_0002]},
        devices={0x2000_0000_0001: FakeDevice(), 0x2000_0000_0002: cpu},
    )
    info = detect_hardware(_sources(load_opencl=_opencl(library)))
    assert info.opencl_devices == (
        OpenCLDevice("Fake GPU", "Fake Vendor", "GPU", 8 * GIB, 2 * GIB, 32, fp64=True),
        OpenCLDevice("Fake CPU", "Other", "DEFAULT+CPU", 16 * GIB, 4 * GIB, 8, fp64=False),
    )
    assert info.notes == ()


def test_a_platform_without_devices_is_skipped_quietly() -> None:
    library = FakeOpenCL(platforms={1: [], 2: [3]}, devices={3: FakeDevice()})
    info = detect_hardware(_sources(load_opencl=_opencl(library)))
    assert [device.name for device in info.opencl_devices] == ["Fake GPU"]
    assert info.notes == ()


def test_failing_opencl_calls_become_notes_and_the_rest_is_kept() -> None:
    library = FakeOpenCL(
        platforms={1: [10], 2: [20, 21]},
        devices={20: FakeDevice(failing_param=0x1010), 21: FakeDevice(name=b"Second")},
        device_errors={1: -6},  # CL_OUT_OF_HOST_MEMORY
    )
    info = detect_hardware(_sources(load_opencl=_opencl(library)))
    assert [device.name for device in info.opencl_devices] == ["Second"]
    assert info.notes == (
        "OpenCL platform 0: clGetDeviceIDs failed with error -6",
        "OpenCL platform 1 device 0: clGetDeviceInfo(0x1010) failed with error -30",
    )


def test_a_failing_platform_query_is_a_note() -> None:
    info = detect_hardware(_sources(load_opencl=_opencl(FakeOpenCL(platform_error=-6))))
    assert info.opencl_devices == ()
    assert info.notes == ("OpenCL: clGetPlatformIDs failed with error -6",)


def test_an_opencl_library_without_the_functions_is_a_note() -> None:
    info = detect_hardware(_sources(load_opencl=_opencl(object())))
    assert info.opencl_devices == ()
    assert len(info.notes) == 1
    assert info.notes[0].startswith("OpenCL:")


def test_a_library_that_cannot_be_set_up_is_a_note() -> None:
    def load() -> object:
        raise AttributeError("function 'clGetPlatformIDs' not found")

    info = detect_hardware(_sources(load_opencl=load))
    assert info.opencl_devices == ()
    assert info.notes == ("cannot load the OpenCL library: function 'clGetPlatformIDs' not found",)


@pytest.mark.parametrize(
    ("device_type", "name"),
    [(1 << 2, "GPU"), (1 << 3, "ACCELERATOR"), (1 << 4, "CUSTOM"), (0x42, "CPU+0x40"), (0, "NONE")],
)
def test_device_type_names(device_type: int, name: str) -> None:
    assert device_type_name(device_type) == name


# ---------------------------------------------------------------------------
# The real computer and imports
# ---------------------------------------------------------------------------


def test_importing_the_module_loads_no_library(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []

    def record(*args: object, **kwargs: object) -> object:
        calls.append(args)
        raise AssertionError("a library was loaded at import time")

    monkeypatch.setattr(ctypes, "CDLL", record)
    monkeypatch.setattr(ctypes, "WinDLL", record, raising=False)
    assert hardware.__file__ is not None
    spec = importlib.util.spec_from_file_location("_hardware_import_probe", hardware.__file__)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert calls == []


def test_this_computer_is_detected_without_an_exception() -> None:
    info = detect_hardware()
    assert info.cpu.logical_cores == os.cpu_count()
    assert info.memory.total_bytes is not None
    assert info.memory.total_bytes > 0
    if info.memory.available_bytes is not None:
        assert 0 < info.memory.available_bytes <= info.memory.total_bytes
    for device in info.opencl_devices:
        assert device.global_memory_bytes > 0


@pytest.mark.skipif(sys.platform != "win32", reason="processor groups exist only on Windows")
def test_this_windows_computer_reports_its_topology() -> None:
    info = detect_hardware()
    assert not [note for note in info.notes if "OpenCL" not in note]
    assert info.cpu.physical_cores is not None
    assert info.cpu.physical_cores >= 1
    assert info.cpu.processor_groups is not None
    assert info.cpu.processor_groups >= 1
    assert info.cpu.efficiency_classes is not None
    assert sum(c.physical_cores for c in info.cpu.efficiency_classes) == info.cpu.physical_cores
    assert info.memory.commit_limit_bytes is not None
    assert info.memory.total_bytes is not None
    assert info.memory.commit_limit_bytes >= info.memory.total_bytes


@pytest.mark.skipif(sys.platform != "linux", reason="/proc/meminfo exists only on Linux")
def test_this_linux_computer_reports_its_commit_limit() -> None:
    info = detect_hardware()
    assert info.memory.commit_limit_bytes is not None
    assert info.cpu.processor_groups is None
    assert info.cpu.efficiency_classes is None
