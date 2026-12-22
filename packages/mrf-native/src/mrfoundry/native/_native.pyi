"""Type stub of the compiled nanobind module (src/native.cpp). Keep the two in sync."""

cpp_standard: int
"""The C++ standard the module was compiled with (the value of ``__cplusplus``)."""

def add(a: int, b: int) -> int:
    """Return a + b. Both arguments must fit in a signed 32-bit integer."""
