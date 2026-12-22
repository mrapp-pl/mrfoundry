// Native extension of mrFOUNDRY (module mrfoundry.native._native).
//
// For now it only proves that the C++20 build and the nanobind binding work. Numeric
// code arrives in later changes, each behind a measurement that shows the need.

#include <cstdint>

#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#include <nanobind/nanobind.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/unique_ptr.h>
#include <nanobind/stl/vector.h>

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

struct Probe { std::vector<double> data; };
}  // namespace

NB_MODULE(_native, m) {
    m.doc() = "Native (C++20) extensions of mrFOUNDRY.";
    m.def("add", &add, nb::arg("a"), nb::arg("b"),
          "Return a + b. Both arguments must fit in a signed 32-bit integer.");
    nb::class_<Probe>(m, "Probe").def("size", [](const Probe& p) { return p.data.size(); });
    m.def("make", [](std::size_t n) { auto p = std::make_unique<Probe>(); p->data.resize(n); return p; });
    m.def("raise_runtime", [](std::string s) { throw std::runtime_error(s); });
    m.def("raise_value", [](std::string s) { throw nb::value_error(s.c_str()); });
    m.def("raise_alloc", []() { throw std::bad_alloc(); });
    m.def("call", [](nb::callable f) { try { f(); } catch (nb::python_error& e) { return std::string(e.what()); } return std::string(); });
    m.def("call_through", [](nb::callable f) { f(); });
    m.def("twice", [](std::vector<std::string> v) { auto w = v; w.insert(w.end(), v.begin(), v.end()); return w; });
    m.def("threads", [](int n) { std::mutex mu; int sum = 0; std::vector<std::thread> ts;
        for (int i = 0; i < n; ++i) ts.emplace_back([&] { std::lock_guard<std::mutex> g(mu); ++sum; });
        for (auto& t : ts) t.join(); return sum; });
    m.attr("cpp_standard") = kCppStandard;
}
