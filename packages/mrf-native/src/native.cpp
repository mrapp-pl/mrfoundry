// Native extension of mrFOUNDRY (module mrfoundry.native._native).
//
// This file holds only the bindings: they check the arguments and move arrays in and out. The
// numeric code is in files of its own that do not know Python.

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <nanobind/nanobind.h>
#include <nanobind/ndarray.h>

#include "triangle_bvh.hpp"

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

using mrfoundry::native::PointView;
using mrfoundry::native::TriangleBvh;
using mrfoundry::native::Vec3;

using InputArray = nb::ndarray<nb::ro, nb::device::cpu>;
template <typename T>
using ResultArray = nb::ndarray<nb::numpy, T, nb::ndim<1>, nb::c_contig>;

// Takes an array as it is: no conversion, so that a wrong type is an error and not a copy.
InputArray array_argument(nb::handle value, const char* name) {
    InputArray array;
    if (!nb::try_cast(value, array, false)) {
        throw nb::type_error((std::string(name) + " must be a plain NumPy array of numbers: native "
                                                  "byte order, no field of a packed structure")
                                 .c_str());
    }
    return array;
}

void check_rows_of_three(const InputArray& array, const char* name) {
    if (array.ndim() == 2 && array.shape(1) == 3) {
        return;
    }
    std::string shape = "(";
    for (std::size_t i = 0; i < array.ndim(); ++i) {
        shape += (i > 0 ? ", " : "") + std::to_string(array.shape(i));
    }
    throw std::invalid_argument(std::string(name) + " must have the shape (n, 3), got " + shape +
                                (array.ndim() == 1 ? ",)" : ")"));
}

PointView point_view(const InputArray& array, const char* name) {
    if (array.dtype() != nb::dtype<double>()) {
        throw nb::type_error((std::string(name) + " must have the dtype float64").c_str());
    }
    check_rows_of_three(array, name);
    constexpr std::ptrdiff_t item = sizeof(double);
    return {static_cast<const std::byte*>(array.data()), array.shape(0),
            static_cast<std::ptrdiff_t>(array.stride(0)) * item,
            static_cast<std::ptrdiff_t>(array.stride(1)) * item};
}

// Copies the faces as 32-bit indices. An index that does not fit becomes an error here; the
// tree checks the others against the number of vertices.
template <typename Index>
std::vector<std::array<std::int32_t, 3>> copy_faces(const InputArray& array) {
    const auto* data = static_cast<const std::byte*>(array.data());
    std::vector<std::array<std::int32_t, 3>> faces(array.shape(0));
    for (std::size_t row = 0; row < faces.size(); ++row) {
        for (std::size_t corner = 0; corner < 3; ++corner) {
            const std::ptrdiff_t offset =
                static_cast<std::ptrdiff_t>(row) * static_cast<std::ptrdiff_t>(array.stride(0)) +
                static_cast<std::ptrdiff_t>(corner) * static_cast<std::ptrdiff_t>(array.stride(1));
            Index index{};
            std::memcpy(&index, data + offset * static_cast<std::ptrdiff_t>(sizeof(Index)),
                        sizeof(Index));
            if (index < 0 || index > std::numeric_limits<std::int32_t>::max()) {
                throw std::invalid_argument("faces row " + std::to_string(row) +
                                            " has the index " + std::to_string(index) +
                                            ", which is negative or does not fit in 32 bits");
            }
            faces[row][corner] = static_cast<std::int32_t>(index);
        }
    }
    return faces;
}

// The mesh is copied while the GIL is held, so no other Python thread can change it between the
// checks and the use.
TriangleBvh build_bvh(nb::handle vertices_m, nb::handle faces) {
    const InputArray vertex_array = array_argument(vertices_m, "vertices_m");
    const PointView view = point_view(vertex_array, "vertices_m");
    const InputArray face_array = array_argument(faces, "faces");
    const bool narrow = face_array.dtype() == nb::dtype<std::int32_t>();
    if (!narrow && face_array.dtype() != nb::dtype<std::int64_t>()) {
        throw nb::type_error("faces must have the dtype int32 or int64");
    }
    check_rows_of_three(face_array, "faces");

    std::vector<Vec3> vertices(view.count);
    for (std::size_t i = 0; i < vertices.size(); ++i) {
        vertices[i] = view[i];
    }
    const auto indices =
        narrow ? copy_faces<std::int32_t>(face_array) : copy_faces<std::int64_t>(face_array);

    const nb::gil_scoped_release release;
    return TriangleBvh(vertices, indices);
}

// The __init__ of the class. nanobind refuses to call it for an object that already has a tree,
// but several threads can pass that check together, because the GIL is free while a tree is
// built. So it is checked again with the GIL held: a tree that another thread may already read is
// never replaced.
void init_bvh(nb::pointer_and_handle<TriangleBvh> self, nb::handle vertices_m, nb::handle faces) {
    TriangleBvh tree = build_bvh(vertices_m, faces);
    if (nb::inst_ready(self.h)) {
        throw nb::type_error("this TriangleBvh was initialized by another thread");
    }
    new (self.p) TriangleBvh(std::move(tree));
}

// Hands a buffer over to a NumPy array, which frees it.
template <typename T>
ResultArray<T> to_numpy(std::unique_ptr<T[]> buffer, std::size_t size) {
    T* data = buffer.get();
    nb::capsule owner(data, [](void* pointer) noexcept { delete[] static_cast<T*>(pointer); });
    // Only now does the capsule own the buffer.
    static_cast<void>(buffer.release());
    return ResultArray<T>(data, {size}, owner);
}

nb::tuple nearest(const TriangleBvh& bvh, nb::handle points_m, std::int64_t threads) {
    const InputArray array = array_argument(points_m, "points_m");
    const PointView points = point_view(array, "points_m");
    // Not make_unique: it would set every value to zero first.
    std::unique_ptr<double[]> distance(new double[points.count]);
    std::unique_ptr<std::int32_t[]> triangle(new std::int32_t[points.count]);
    {
        const nb::gil_scoped_release release;
        bvh.nearest(points, threads, distance.get(), triangle.get());
    }
    return nb::make_tuple(to_numpy(std::move(distance), points.count),
                          to_numpy(std::move(triangle), points.count));
}

}  // namespace

NB_MODULE(_native, m) {
    m.doc() = "Native (C++20) extensions of mrFOUNDRY.";
    m.def("add", &add, nb::arg("a"), nb::arg("b"),
          "Return a + b. Both arguments must fit in a signed 32-bit integer.");
    // __init__ and not nb::new_: with a __new__ of our own, object.__new__(TriangleBvh) would no
    // longer be refused by Python, and the object it returns aborts the process when it is freed.
    nb::class_<TriangleBvh>(m, "TriangleBvh",
                            "Exact distance from points to the nearest triangle of a mesh.")
        .def("__init__", &init_bvh, nb::arg("vertices_m"), nb::arg("faces"))
        .def_prop_ro("triangle_count", &TriangleBvh::triangle_count,
                     "Number of triangles, the degenerate ones included.")
        .def("nearest", &nearest, nb::arg("points_m"), nb::kw_only(), nb::arg("threads") = 1,
             "Return (distance_m, triangle) for every point: float64 distances and int32 rows of "
             "the face array.");
    m.attr("cpp_standard") = kCppStandard;
}
