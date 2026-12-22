// Native extension of mrFOUNDRY (module mrfoundry.native._native).
//
// For now it only proves that the C++20 build and the nanobind binding work. Numeric
// code arrives in later changes, each behind a measurement that shows the need.

#include <cstdint>

#include <nanobind/nanobind.h>

namespace nb = nanobind;

namespace {

// The C++ standard the module was compiled with, as the compiler reports it. MSVC keeps
// __cplusplus at 199711L unless /Zc:__cplusplus is set, so it is read from _MSVC_LANG there.
#if defined(_MSVC_LANG)
constexpr long kCppStandard = _MSVC_LANG;
#else
constexpr long kCppStandard = __cplusplus;
#endif

static_assert(kCppStandard >= 202002L, "mrf-native must be compiled as C++20 or later");

// 32-bit inputs and a 64-bit result: the sum can never overflow.
std::int64_t add(std::int32_t a, std::int32_t b) {
    return static_cast<std::int64_t>(a) + static_cast<std::int64_t>(b);
}

}  // namespace

NB_MODULE(_native, m) {
    m.doc() = "Native (C++20) extensions of mrFOUNDRY.";
    m.def("add", &add, nb::arg("a"), nb::arg("b"),
          "Return a + b. Both arguments must fit in a signed 32-bit integer.");
    m.attr("cpp_standard") = kCppStandard;
}
