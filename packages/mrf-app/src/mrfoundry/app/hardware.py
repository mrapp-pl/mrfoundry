"""Report the computer's processor, memory and OpenCL devices.

The ``mrf hardware`` command (:mod:`mrfoundry.app.cli_hardware`), the memory budget for heavy
computations (:mod:`mrfoundry.app.compute_budget`) and the compute settings dialog
(:mod:`mrfoundry.app.compute_settings_dialog`) need to know what the computer offers.
:func:`detect_hardware` asks the operating system and returns a frozen :class:`HardwareInfo`:

- processor cores: logical and physical; on Windows also the processor groups and the cores of
  each efficiency class (performance and efficiency cores), from
  ``GetLogicalProcessorInformationEx``;
- physical memory: total, available and the commit limit, from ``GlobalMemoryStatusEx`` on
  Windows and ``/proc/meminfo`` (or ``os.sysconf``) elsewhere;
- OpenCL devices, from the OpenCL ICD loader (``OpenCL.dll``, ``libOpenCL.so.1``) through
  ``ctypes``.

Nothing is loaded when this module is imported: the system libraries are opened only inside
:func:`detect_hardware`. The function never raises. A field the operating system does not
report is ``None``, a missing OpenCL library gives no devices, and a call that fails is
described in :attr:`HardwareInfo.notes`.

All sizes are in bytes (``_bytes`` suffix, AGENTS.md rule 1).
"""

import ctypes
import os
import struct
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Operating system and OpenCL API values (not physical constants: fixed by the APIs)
# ---------------------------------------------------------------------------

# /proc/meminfo writes sizes in "kB", which the kernel means as KiB (proc(5)).
_MEMINFO_UNIT_BYTES = 1024

# GetLogicalProcessorInformationEx: LOGICAL_PROCESSOR_RELATIONSHIP values (winnt.h).
_RELATION_PROCESSOR_CORE = 0
_RELATION_GROUP = 4
_RELATION_ALL = 0xFFFF

# Byte layout of SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX (winnt.h): a header of two DWORDs
# (Relationship, Size), then the PROCESSOR_RELATIONSHIP or GROUP_RELATIONSHIP union member.
_SLPI_HEADER = struct.Struct("<II")
_CORE_EFFICIENCY_CLASS_OFFSET = 9  # header + BYTE Flags
_CORE_GROUP_COUNT_OFFSET = 30  # header + BYTE Flags, BYTE EfficiencyClass, BYTE Reserved[20]
_CORE_GROUP_MASK_OFFSET = 32  # GROUP_AFFINITY array, aligned to 8 bytes
_GROUP_AFFINITY_TAIL_BYTES = 8  # after the pointer-sized KAFFINITY Mask: WORD Group, Reserved[3]
_GROUP_ACTIVE_COUNT_OFFSET = 10  # header + WORD MaximumGroupCount
_WORD = struct.Struct("<H")

# OpenCL (CL/cl.h, CL/cl_ext.h of the Khronos OpenCL-Headers).
_CL_SUCCESS = 0
_CL_DEVICE_NOT_FOUND = -1
_CL_PLATFORM_NOT_FOUND_KHR = -1001
_CL_DEVICE_TYPE_ALL = 0xFFFFFFFF
_CL_DEVICE_TYPE = 0x1000
_CL_DEVICE_MAX_COMPUTE_UNITS = 0x1002
_CL_DEVICE_MAX_MEM_ALLOC_SIZE = 0x1010
_CL_DEVICE_GLOBAL_MEM_SIZE = 0x101F
_CL_DEVICE_NAME = 0x102B
_CL_DEVICE_VENDOR = 0x102C
_CL_DEVICE_EXTENSIONS = 0x1030
_CL_DEVICE_TYPE_NAMES = (
    (1 << 0, "DEFAULT"),
    (1 << 1, "CPU"),
    (1 << 2, "GPU"),
    (1 << 3, "ACCELERATOR"),
    (1 << 4, "CUSTOM"),
)
_FP64_EXTENSION = "cl_khr_fp64"

_OPENCL_LIBRARY = {
    "win32": "OpenCL.dll",
    "darwin": "/System/Library/Frameworks/OpenCL.framework/OpenCL",
}
_OPENCL_LIBRARY_DEFAULT = "libOpenCL.so.1"


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EfficiencyClassCores:
    """The cores of one efficiency class (Windows only)."""

    efficiency_class: int
    """Windows' ``EfficiencyClass``: a higher value is a faster core (0 when all are equal)."""

    physical_cores: int
    """Physical cores of this class."""

    logical_cores: int
    """Logical processors of these cores (more than the cores with simultaneous multithreading)."""


@dataclass(frozen=True)
class CpuInfo:
    """Processor topology."""

    logical_cores: int | None
    """Logical processors the operating system reports (``os.cpu_count()``)."""

    physical_cores: int | None
    """Physical cores, or ``None`` where the operating system does not report them."""

    processor_groups: int | None
    """Active processor groups on Windows; ``None`` elsewhere."""

    efficiency_classes: tuple[EfficiencyClassCores, ...] | None
    """Cores per efficiency class on Windows, lowest class first; ``None`` elsewhere."""


@dataclass(frozen=True)
class MemoryInfo:
    """Physical memory; a field is ``None`` where the operating system does not report it."""

    total_bytes: int | None
    """Physical memory the operating system can use (``MemTotal``, ``ullTotalPhys``).

    Not reduced by container limits (cgroups): inside a container this is the host's memory.
    """

    available_bytes: int | None
    """Physical memory available to new allocations without swapping.

    On a system without ``/proc/meminfo`` this is the free memory from ``os.sysconf``, a lower
    bound of the available memory.
    """

    commit_limit_bytes: int | None
    """Commit limit the operating system reports; its meaning differs between systems.

    On Windows it is ``ullTotalPageFile``: physical memory plus the page files, enforced for
    every allocation. On Linux it is ``CommitLimit`` from ``/proc/meminfo``: swap plus
    ``vm.overcommit_ratio`` percent of the physical memory (half by default), enforced only
    when ``vm.overcommit_memory`` is 2, so it can be smaller than :attr:`total_bytes` and is
    not an upper bound of what a process may allocate there.
    """


@dataclass(frozen=True)
class OpenCLDevice:
    """One OpenCL device."""

    name: str
    vendor: str
    device_type: str
    """Device type names joined with ``+``, for example ``GPU`` or ``CPU``."""

    global_memory_bytes: int
    max_allocation_bytes: int
    """Largest single buffer the device allows (``CL_DEVICE_MAX_MEM_ALLOC_SIZE``)."""

    compute_units: int
    fp64: bool
    """Whether the device has the ``cl_khr_fp64`` extension (double precision)."""


@dataclass(frozen=True)
class HardwareInfo:
    """Result of :func:`detect_hardware`."""

    cpu: CpuInfo
    memory: MemoryInfo
    opencl_devices: tuple[OpenCLDevice, ...]
    notes: tuple[str, ...]
    """Calls that failed, in plain text (for the log); empty when everything was read."""


# ---------------------------------------------------------------------------
# Sources (the real ones, or fakes in tests)
# ---------------------------------------------------------------------------


def _read_text(path: str) -> str:
    with open(path, encoding="ascii", errors="replace") as file:
        return file.read()


def _sysconf(name: str) -> int:
    sysconf = getattr(os, "sysconf", None)
    if sysconf is None:
        raise OSError("os.sysconf is not available on this system")
    return int(sysconf(name))


def _load_kernel32() -> Any:
    win_dll = getattr(ctypes, "WinDLL", ctypes.CDLL)
    return win_dll("kernel32")


def _load_opencl(platform: str) -> Any:
    """Open the OpenCL ICD loader and declare the argument types of the three calls used."""
    loader = getattr(ctypes, "WinDLL", ctypes.CDLL) if platform == "win32" else ctypes.CDLL
    library = loader(_OPENCL_LIBRARY.get(platform, _OPENCL_LIBRARY_DEFAULT))
    uint_p = ctypes.POINTER(ctypes.c_uint32)
    size_p = ctypes.POINTER(ctypes.c_size_t)
    library.clGetPlatformIDs.restype = ctypes.c_int32
    library.clGetPlatformIDs.argtypes = [ctypes.c_uint32, ctypes.c_void_p, uint_p]
    library.clGetDeviceIDs.restype = ctypes.c_int32
    library.clGetDeviceIDs.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.c_uint32,
        ctypes.c_void_p,
        uint_p,
    ]
    library.clGetDeviceInfo.restype = ctypes.c_int32
    library.clGetDeviceInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_size_t,
        ctypes.c_void_p,
        size_p,
    ]
    return library


@dataclass(frozen=True)
class HardwareSources:
    """Where :func:`detect_hardware` reads from; tests replace these with fakes."""

    platform: str
    """``sys.platform`` of the computer."""

    cpu_count: Callable[[], int | None]
    read_text: Callable[[str], str]
    """Reads a text file such as ``/proc/meminfo``; raises ``OSError`` when it cannot."""

    sysconf: Callable[[str], int]
    """``os.sysconf``; raises ``OSError`` or ``ValueError`` when a name is not supported."""

    load_kernel32: Callable[[], Any]
    """Returns Windows' ``kernel32`` library (a ``ctypes`` library object)."""

    load_opencl: Callable[[], Any]
    """Returns the OpenCL library; raises ``OSError`` when it is not installed."""

    @classmethod
    def this_computer(cls) -> "HardwareSources":
        """Return the sources of the computer this runs on (nothing is loaded yet)."""
        platform = sys.platform
        return cls(
            platform=platform,
            cpu_count=os.cpu_count,
            read_text=_read_text,
            sysconf=_sysconf,
            load_kernel32=_load_kernel32,
            load_opencl=lambda: _load_opencl(platform),
        )


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def detect_hardware(sources: HardwareSources | None = None) -> HardwareInfo:
    """Return the processor, memory and OpenCL devices of this computer.

    Only reads: it changes nothing and loads the system libraries on demand. Never raises; a
    call that fails leaves its fields ``None`` (or the device list empty) and adds a line to
    :attr:`HardwareInfo.notes`.

    Args:
        sources: where to read from; the computer this runs on when ``None``.
    """
    src = sources if sources is not None else HardwareSources.this_computer()
    notes: list[str] = []
    return HardwareInfo(
        cpu=_detect_cpu(src, notes),
        memory=_detect_memory(src, notes),
        opencl_devices=_detect_opencl(src, notes),
        notes=tuple(notes),
    )


def _detect_cpu(src: HardwareSources, notes: list[str]) -> CpuInfo:
    logical: int | None = None
    try:
        logical = src.cpu_count()
    except Exception as exc:
        notes.append(f"cannot count the logical processors: {exc}")
    if src.platform == "win32":
        try:
            buffer = _logical_processor_information(src.load_kernel32())
            physical, groups, classes = parse_logical_processor_information(
                buffer, pointer_size_bytes=ctypes.sizeof(ctypes.c_void_p)
            )
        except Exception as exc:
            notes.append(f"GetLogicalProcessorInformationEx failed: {exc}")
            return CpuInfo(logical, None, None, None)
        return CpuInfo(logical, physical, groups, classes)
    cpuinfo_cores: int | None = None
    try:
        cpuinfo_cores = parse_cpuinfo_physical_cores(src.read_text("/proc/cpuinfo"))
    except OSError:
        pass  # No /proc/cpuinfo (not Linux): the system does not report physical cores here.
    except Exception as exc:
        notes.append(f"cannot read /proc/cpuinfo: {exc}")
    return CpuInfo(logical, cpuinfo_cores, None, None)


def _logical_processor_information(kernel32: Any) -> bytes:
    """Call ``GetLogicalProcessorInformationEx(RelationAll)`` and return the raw buffer."""
    length = ctypes.c_uint32(0)
    # The first call only reports the needed size (and fails with ERROR_INSUFFICIENT_BUFFER).
    kernel32.GetLogicalProcessorInformationEx(_RELATION_ALL, None, ctypes.pointer(length))
    if length.value == 0:
        raise OSError("the size query returned no length")
    buffer = ctypes.create_string_buffer(length.value)
    if not kernel32.GetLogicalProcessorInformationEx(_RELATION_ALL, buffer, ctypes.pointer(length)):
        raise OSError("the call returned FALSE")
    return buffer.raw[: length.value]


def parse_logical_processor_information(
    buffer: bytes, *, pointer_size_bytes: int
) -> tuple[int | None, int | None, tuple[EfficiencyClassCores, ...]]:
    """Parse a ``SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX`` buffer.

    Args:
        buffer: the records ``GetLogicalProcessorInformationEx`` wrote.
        pointer_size_bytes: size of ``KAFFINITY`` (a pointer) in the calling process.

    Returns:
        The physical cores (``None`` without a core record), the active processor groups
        (``None`` without a group record), and the cores per efficiency class, lowest class
        first.

    Raises:
        ValueError: the buffer is malformed.
    """
    physical = 0
    groups: int | None = None
    per_class: dict[int, tuple[int, int]] = {}
    offset = 0
    while offset < len(buffer):
        if offset + _SLPI_HEADER.size > len(buffer):
            raise ValueError("truncated record header")
        relationship, size = _SLPI_HEADER.unpack_from(buffer, offset)
        if size < _SLPI_HEADER.size or offset + size > len(buffer):
            raise ValueError(f"bad record size {size} at offset {offset}")
        record = buffer[offset : offset + size]
        if relationship == _RELATION_PROCESSOR_CORE:
            physical += 1
            efficiency_class = record[_CORE_EFFICIENCY_CLASS_OFFSET]
            logical = _core_logical_processors(record, pointer_size_bytes)
            cores, threads = per_class.get(efficiency_class, (0, 0))
            per_class[efficiency_class] = (cores + 1, threads + logical)
        elif relationship == _RELATION_GROUP:
            (groups,) = _WORD.unpack_from(record, _GROUP_ACTIVE_COUNT_OFFSET)
        offset += size
    classes = tuple(
        EfficiencyClassCores(cls, cores, threads)
        for cls, (cores, threads) in sorted(per_class.items())
    )
    return physical or None, groups, classes


def _core_logical_processors(record: bytes, pointer_size_bytes: int) -> int:
    """Count the set bits of the GROUP_AFFINITY masks of one processor core record."""
    (group_count,) = _WORD.unpack_from(record, _CORE_GROUP_COUNT_OFFSET)
    logical = 0
    for index in range(group_count):
        start = _CORE_GROUP_MASK_OFFSET + index * (pointer_size_bytes + _GROUP_AFFINITY_TAIL_BYTES)
        mask = record[start : start + pointer_size_bytes]
        if len(mask) != pointer_size_bytes:
            raise ValueError("truncated GROUP_AFFINITY mask")
        logical += int.from_bytes(mask, "little").bit_count()
    return logical


def parse_cpuinfo_physical_cores(text: str) -> int | None:
    """Count the physical cores in Linux's ``/proc/cpuinfo``.

    A core is a distinct pair of ``physical id`` and ``core id``. Returns ``None`` when a
    processor entry lacks either field (for example on many ARM systems).
    """
    cores: set[tuple[str, str]] = set()
    for block in text.split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                fields[key.strip()] = value.strip()
        if "processor" not in fields:
            continue
        if "physical id" not in fields or "core id" not in fields:
            return None
        cores.add((fields["physical id"], fields["core id"]))
    return len(cores) or None


class _MemoryStatusEx(ctypes.Structure):
    """Windows' MEMORYSTATUSEX."""

    _fields_ = (
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    )


_NO_MEMORY = MemoryInfo(None, None, None)


def _detect_memory(src: HardwareSources, notes: list[str]) -> MemoryInfo:
    if src.platform == "win32":
        try:
            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if not src.load_kernel32().GlobalMemoryStatusEx(ctypes.pointer(status)):
                raise OSError("the call returned FALSE")
        except Exception as exc:
            notes.append(f"GlobalMemoryStatusEx failed: {exc}")
            return _NO_MEMORY
        return MemoryInfo(status.ullTotalPhys, status.ullAvailPhys, status.ullTotalPageFile)
    try:
        return parse_meminfo(src.read_text("/proc/meminfo"))
    except OSError:
        pass  # Not Linux: fall back to os.sysconf below.
    except Exception as exc:
        notes.append(f"cannot read /proc/meminfo: {exc}")
    return _memory_from_sysconf(src, notes)


def parse_meminfo(text: str) -> MemoryInfo:
    """Read ``MemTotal``, ``MemAvailable`` and ``CommitLimit`` from Linux's ``/proc/meminfo``.

    A field that is missing (``MemAvailable`` before Linux 3.14) is ``None``.

    Raises:
        ValueError: a field has a value that is not a number of kB.
    """
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        if not sep or key not in ("MemTotal", "MemAvailable", "CommitLimit"):
            continue
        parts = rest.split()
        if len(parts) != 2 or parts[1] != "kB":
            raise ValueError(f"unexpected {key} line: {line!r}")
        values[key] = int(parts[0]) * _MEMINFO_UNIT_BYTES
    return MemoryInfo(values.get("MemTotal"), values.get("MemAvailable"), values.get("CommitLimit"))


def _memory_from_sysconf(src: HardwareSources, notes: list[str]) -> MemoryInfo:
    try:
        page_bytes = src.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError) as exc:
        notes.append(f"cannot read the memory page size: {exc}")
        return _NO_MEMORY

    def pages(name: str) -> int | None:
        try:
            count = src.sysconf(name)
        except (OSError, ValueError):
            return None  # The system does not report this field.
        return count * page_bytes if count >= 0 else None

    return MemoryInfo(pages("SC_PHYS_PAGES"), pages("SC_AVPHYS_PAGES"), None)


def _detect_opencl(src: HardwareSources, notes: list[str]) -> tuple[OpenCLDevice, ...]:
    try:
        library = src.load_opencl()
    except OSError:
        return ()  # No OpenCL library installed: no devices.
    except Exception as exc:
        notes.append(f"cannot load the OpenCL library: {exc}")
        return ()
    try:
        platforms = _opencl_platforms(library)
    except Exception as exc:
        notes.append(f"OpenCL: {exc}")
        return ()
    devices: list[OpenCLDevice] = []
    for platform_index, platform in enumerate(platforms):
        try:
            handles = _opencl_device_ids(library, platform)
        except Exception as exc:
            notes.append(f"OpenCL platform {platform_index}: {exc}")
            continue
        for device_index, handle in enumerate(handles):
            try:
                devices.append(_opencl_device(library, handle))
            except Exception as exc:
                notes.append(f"OpenCL platform {platform_index} device {device_index}: {exc}")
    return tuple(devices)


def _opencl_platforms(library: Any) -> list[int]:
    count = ctypes.c_uint32(0)
    error = library.clGetPlatformIDs(ctypes.c_uint32(0), None, ctypes.pointer(count))
    if error == _CL_PLATFORM_NOT_FOUND_KHR or (error == _CL_SUCCESS and count.value == 0):
        return []
    if error != _CL_SUCCESS:
        raise OSError(f"clGetPlatformIDs failed with error {error}")
    ids = (ctypes.c_void_p * count.value)()
    error = library.clGetPlatformIDs(ctypes.c_uint32(count.value), ids, ctypes.pointer(count))
    if error != _CL_SUCCESS:
        raise OSError(f"clGetPlatformIDs failed with error {error}")
    return [handle for handle in ids[: count.value] if handle is not None]


def _opencl_device_ids(library: Any, platform: int) -> list[int]:
    count = ctypes.c_uint32(0)
    device_type = ctypes.c_uint64(_CL_DEVICE_TYPE_ALL)
    error = library.clGetDeviceIDs(
        ctypes.c_void_p(platform), device_type, ctypes.c_uint32(0), None, ctypes.pointer(count)
    )
    if error == _CL_DEVICE_NOT_FOUND or (error == _CL_SUCCESS and count.value == 0):
        return []
    if error != _CL_SUCCESS:
        raise OSError(f"clGetDeviceIDs failed with error {error}")
    ids = (ctypes.c_void_p * count.value)()
    error = library.clGetDeviceIDs(
        ctypes.c_void_p(platform),
        device_type,
        ctypes.c_uint32(count.value),
        ids,
        ctypes.pointer(count),
    )
    if error != _CL_SUCCESS:
        raise OSError(f"clGetDeviceIDs failed with error {error}")
    return [handle for handle in ids[: count.value] if handle is not None]


def _opencl_device(library: Any, device: int) -> OpenCLDevice:
    extensions = _device_string(library, device, _CL_DEVICE_EXTENSIONS)
    return OpenCLDevice(
        name=_device_string(library, device, _CL_DEVICE_NAME),
        vendor=_device_string(library, device, _CL_DEVICE_VENDOR),
        device_type=device_type_name(
            _device_scalar(library, device, _CL_DEVICE_TYPE, ctypes.c_uint64)
        ),
        global_memory_bytes=_device_scalar(
            library, device, _CL_DEVICE_GLOBAL_MEM_SIZE, ctypes.c_uint64
        ),
        max_allocation_bytes=_device_scalar(
            library, device, _CL_DEVICE_MAX_MEM_ALLOC_SIZE, ctypes.c_uint64
        ),
        compute_units=_device_scalar(
            library, device, _CL_DEVICE_MAX_COMPUTE_UNITS, ctypes.c_uint32
        ),
        fp64=_FP64_EXTENSION in extensions.split(),
    )


def _device_string(library: Any, device: int, param: int) -> str:
    size = ctypes.c_size_t(0)
    _check_device_info(
        library.clGetDeviceInfo(
            ctypes.c_void_p(device),
            ctypes.c_uint32(param),
            ctypes.c_size_t(0),
            None,
            ctypes.pointer(size),
        ),
        param,
    )
    buffer = ctypes.create_string_buffer(size.value)
    _check_device_info(
        library.clGetDeviceInfo(
            ctypes.c_void_p(device),
            ctypes.c_uint32(param),
            ctypes.c_size_t(size.value),
            buffer,
            None,
        ),
        param,
    )
    return buffer.raw.split(b"\0", 1)[0].decode("utf-8", errors="replace").strip()


def _device_scalar(
    library: Any, device: int, param: int, ctype: type[ctypes.c_uint64] | type[ctypes.c_uint32]
) -> int:
    """Read an unsigned integer device property of the C type ``ctype`` (cl_ulong or cl_uint)."""
    value = ctype(0)
    _check_device_info(
        library.clGetDeviceInfo(
            ctypes.c_void_p(device),
            ctypes.c_uint32(param),
            ctypes.c_size_t(ctypes.sizeof(value)),
            ctypes.pointer(value),
            None,
        ),
        param,
    )
    return int(value.value)


def _check_device_info(error: int, param: int) -> None:
    if error != _CL_SUCCESS:
        raise OSError(f"clGetDeviceInfo(0x{param:04X}) failed with error {error}")


def device_type_name(device_type: int) -> str:
    """Return the names of the bits of an OpenCL ``cl_device_type``, joined with ``+``."""
    names = [name for bit, name in _CL_DEVICE_TYPE_NAMES if device_type & bit]
    known = 0
    for bit, _ in _CL_DEVICE_TYPE_NAMES:
        known |= bit
    if device_type & ~known:
        names.append(f"0x{device_type & ~known:X}")
    return "+".join(names) or "NONE"
