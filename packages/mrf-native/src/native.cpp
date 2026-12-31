// Native extension of mrFOUNDRY (module mrfoundry.native._native).
//
// This file holds only the bindings: they check the arguments and move arrays in and out. The
// numeric code is in files of its own that do not know Python.

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <functional>
#include <limits>
#include <memory>
#include <mutex>
#include <new>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <nanobind/nanobind.h>
#include <nanobind/ndarray.h>

#include "basins.hpp"
#include "column_pieces.hpp"
#include "conduction_step.hpp"
#include "fill_order.hpp"
#include "filling_flow.hpp"
#include "parallel_blocks.hpp"
#include "spheres.hpp"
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

using mrfoundry::native::BoxHeat;
using mrfoundry::native::CellBox;
using mrfoundry::native::CellContents;
using mrfoundry::native::ColumnPieces;
using mrfoundry::native::ConductionStep;
using mrfoundry::native::FillingFlow;
using mrfoundry::native::FillingInput;
using mrfoundry::native::FillingNumbers;
using mrfoundry::native::MaterialCurves;
using mrfoundry::native::NewState;
using mrfoundry::native::OldState;
using mrfoundry::native::OuterFaceGroup;
using mrfoundry::native::OwnContacts;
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

std::string shape_text(const InputArray& array) {
    std::string shape = "(";
    for (std::size_t i = 0; i < array.ndim(); ++i) {
        shape += (i > 0 ? ", " : "") + std::to_string(array.shape(i));
    }
    return shape + (array.ndim() == 1 ? ",)" : ")");
}

void check_rows_of_three(const InputArray& array, const char* name) {
    if (array.ndim() == 2 && array.shape(1) == 3) {
        return;
    }
    throw std::invalid_argument(std::string(name) + " must have the shape (n, 3), got " +
                                shape_text(array));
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

// --- the conduction step ------------------------------------------------------------------

template <typename T>
T scalar_argument(nb::handle value, const char* name) {
    T result{};
    if (!nb::try_cast(value, result, false)) {
        throw nb::type_error((std::string(name) + " has a value of the wrong type").c_str());
    }
    return result;
}

double number_argument(nb::handle value, const char* name) {
    double result = 0.0;
    if (!nb::try_cast(value, result)) {  // converts an int as well
        throw nb::type_error((std::string(name) + " must be a number").c_str());
    }
    return result;
}

// A copy of a one-dimensional array of exactly this type.
template <typename T>
std::vector<T> copy_values(nb::handle value, const char* name, const char* dtype) {
    const InputArray array = array_argument(value, name);
    if (array.dtype() != nb::dtype<T>()) {
        throw nb::type_error((std::string(name) + " must have the dtype " + dtype).c_str());
    }
    if (array.ndim() != 1) {
        throw std::invalid_argument(std::string(name) + " must have one dimension, got the shape " +
                                    shape_text(array));
    }
    const auto* data = static_cast<const std::byte*>(array.data());
    const auto stride = static_cast<std::ptrdiff_t>(array.stride(0)) *
                        static_cast<std::ptrdiff_t>(sizeof(T));
    std::vector<T> values(array.shape(0));
    for (std::size_t i = 0; i < values.size(); ++i) {
        std::memcpy(&values[i], data + static_cast<std::ptrdiff_t>(i) * stride, sizeof(T));
    }
    return values;
}

std::vector<double> copy_doubles(nb::handle value, const char* name) {
    return copy_values<double>(value, name, "float64");
}

// Whether the elements lie one after the other in C order. A stride along an axis with one
// element does not matter.
bool is_c_contiguous(const InputArray& array) {
    std::int64_t expected = 1;
    for (std::size_t axis = array.ndim(); axis-- > 0;) {
        if (array.shape(axis) != 1 && array.stride(axis) != expected) {
            return false;
        }
        expected *= static_cast<std::int64_t>(array.shape(axis));
    }
    return true;
}

// The length is the number of entries that the tuple holds. nb::len() calls __len__, which a
// subclass can define to say more, and the entries are read without a check.
bool is_tuple_of(nb::handle value, std::size_t size) {
    return nb::isinstance<nb::tuple>(value) && nb::borrow<nb::tuple>(value).size() == size;
}

nb::tuple tuple_argument(nb::handle value, std::size_t size, const char* name) {
    if (!is_tuple_of(value, size)) {
        throw nb::type_error((std::string("every entry of ") + name + " must be a tuple of " +
                              std::to_string(size) + " values")
                                 .c_str());
    }
    return nb::borrow<nb::tuple>(value);
}

ConductionStep build_conduction_step(nb::handle material_ids, const nb::tuple& spacing_m,
                                     const nb::list& materials, nb::handle contact_resistance,
                                     const nb::list& outer_faces, const nb::list& own_contacts,
                                     nb::handle contents) {
    const InputArray ids = array_argument(material_ids, "material_ids");
    if (ids.dtype() != nb::dtype<std::uint8_t>()) {
        throw nb::type_error("material_ids must have the dtype uint8");
    }
    if (ids.ndim() != 3 || ids.size() == 0 || !is_c_contiguous(ids)) {
        throw std::invalid_argument(
            "material_ids must be C-contiguous with three dimensions and at least one cell, got "
            "the shape " +
            shape_text(ids));
    }
    const nb::tuple widths = tuple_argument(spacing_m, 3, "spacing_m");
    std::array<double, 3> spacing{};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        spacing[axis] = number_argument(widths[axis], "spacing_m");
    }

    // Reading a number can run Python code (__float__), which could change the lists. So both loops
    // go over a copy.
    std::vector<MaterialCurves> curves;
    const nb::tuple material_entries(materials);
    const nb::tuple outer_face_entries(outer_faces);
    const nb::tuple own_contact_entries(own_contacts);
    for (const nb::handle item : material_entries) {
        const nb::tuple entry = tuple_argument(item, 8, "materials");
        curves.push_back({scalar_argument<std::int64_t>(entry[0], "the material ID"),
                          copy_doubles(entry[1], "node_temperature_k"),
                          copy_doubles(entry[2], "node_enthalpy_j_per_m3"),
                          copy_doubles(entry[3], "linear_j_per_m3"),
                          copy_doubles(entry[4], "quadratic_j_per_m3"),
                          number_argument(entry[5], "enthalpy_rounding_j_per_m3"),
                          copy_doubles(entry[6], "conductivity_temperature_k"),
                          copy_doubles(entry[7], "conductivity_w_per_m_k")});
    }

    const InputArray contact = array_argument(contact_resistance, "contact_resistance_m2_k_per_w");
    if (contact.dtype() != nb::dtype<double>()) {
        throw nb::type_error("contact_resistance_m2_k_per_w must have the dtype float64");
    }
    if (contact.ndim() != 2 || contact.shape(0) != contact.shape(1) || !is_c_contiguous(contact)) {
        throw std::invalid_argument(
            "contact_resistance_m2_k_per_w must be a square, C-contiguous matrix, got the shape " +
            shape_text(contact));
    }
    std::vector<double> resistances(contact.size());
    if (!resistances.empty()) {
        std::memcpy(resistances.data(), contact.data(), resistances.size() * sizeof(double));
    }

    std::vector<OuterFaceGroup> groups;
    for (const nb::handle item : outer_face_entries) {
        const nb::tuple entry = tuple_argument(item, 4, "outer_faces");
        groups.push_back({copy_values<std::int64_t>(entry[0], "the cells of outer faces", "int64"),
                          scalar_argument<std::int64_t>(entry[1], "the axis of outer faces"),
                          number_argument(entry[2], "the temperature of outer faces"),
                          number_argument(entry[3], "the resistance of outer faces")});
    }
    std::array<OwnContacts, 3> own;
    for (const nb::handle item : own_contact_entries) {
        const nb::tuple entry = tuple_argument(item, 3, "own_contacts");
        const auto axis = scalar_argument<std::int64_t>(entry[0], "the axis of own_contacts");
        if (axis < 0 || axis > 2 || !own[static_cast<std::size_t>(axis)].cells.empty()) {
            throw std::invalid_argument("own_contacts must have the axes 0, 1 and 2 at most once");
        }
        own[static_cast<std::size_t>(axis)] = {
            copy_values<std::int64_t>(entry[1], "the cells of own_contacts", "int64"),
            copy_doubles(entry[2], "the resistances of own_contacts")};
    }
    CellContents own_contents;
    if (!contents.is_none()) {
        if (!is_tuple_of(contents, 2)) {
            throw nb::type_error("contents must be a tuple of the cells and their contents");
        }
        const auto entry = nb::borrow<nb::tuple>(contents);
        own_contents = {copy_values<std::int64_t>(entry[0], "the cells of contents", "int64"),
                        copy_doubles(entry[1], "the values of contents")};
    }
    return ConductionStep({ids.shape(0), ids.shape(1), ids.shape(2)},
                          static_cast<const std::uint8_t*>(ids.data()), spacing, curves,
                          std::move(resistances), contact.shape(0), groups, own, own_contents);
}

// Reading the arguments can run Python code, so another thread can get past nanobind's check
// that the object is new. It is checked again, as in init_bvh.
void init_conduction_step(nb::pointer_and_handle<ConductionStep> self, nb::handle material_ids,
                          const nb::tuple& spacing_m, const nb::list& materials,
                          nb::handle contact_resistance, const nb::list& outer_faces,
                          const nb::list& own_contacts, nb::handle contents) {
    ConductionStep step = build_conduction_step(material_ids, spacing_m, materials,
                                                contact_resistance, outer_faces, own_contacts,
                                                contents);
    if (nb::inst_ready(self.h)) {
        throw nb::type_error("this ConductionStep was initialized by another thread");
    }
    new (self.p) ConductionStep(std::move(step));
}

// A float64 array of the shape of the grid, in C order, used in place.
InputArray field_argument(const ConductionStep& step, nb::handle value, const char* name) {
    InputArray array = array_argument(value, name);
    if (array.dtype() != nb::dtype<double>()) {
        throw nb::type_error((std::string(name) + " must have the dtype float64").c_str());
    }
    const auto& shape = step.shape();
    if (array.ndim() != 3 || array.shape(0) != shape[0] || array.shape(1) != shape[1] ||
        array.shape(2) != shape[2]) {
        throw std::invalid_argument(std::string(name) + " must have the shape of the grid (" +
                                    std::to_string(shape[0]) + ", " + std::to_string(shape[1]) +
                                    ", " + std::to_string(shape[2]) + "), got " +
                                    shape_text(array));
    }
    if (!is_c_contiguous(array) ||
        reinterpret_cast<std::uintptr_t>(array.data()) % alignof(double) != 0) {
        throw std::invalid_argument(std::string(name) + " must be C-contiguous and aligned");
    }
    return array;
}

using OutputArray = nb::ndarray<nb::device::cpu>;

OutputArray output_field_argument(const ConductionStep& step, nb::handle value, const char* name) {
    static_cast<void>(field_argument(step, value, name));
    OutputArray array;
    if (!nb::try_cast(value, array, false)) {
        throw std::invalid_argument(std::string(name) + " must be writable");
    }
    return array;
}

// Whether two ranges of memory overlap.
bool share_memory(const double* begin, const double* end, const double* other_begin,
                  const double* other_end) {
    const std::less<const double*> before_in_memory;  // defined for any two pointers
    return before_in_memory(begin, other_end) && before_in_memory(other_begin, end);
}

// The four fields of a step, held while the core uses their memory.
struct Fields {
    Fields(const ConductionStep& step, nb::handle old_enthalpy, nb::handle old_temperature,
           nb::handle new_enthalpy, nb::handle new_temperature)
        : enthalpy(field_argument(step, old_enthalpy, "old_enthalpy_j_per_m3")),
          temperature(field_argument(step, old_temperature, "old_temperature_k")),
          enthalpy_out(output_field_argument(step, new_enthalpy, "new_enthalpy_j_per_m3")),
          temperature_out(output_field_argument(step, new_temperature, "new_temperature_k")) {
        if (overlaps(after().enthalpy, after().temperature) ||
            overlaps(after().enthalpy, before().enthalpy) ||
            overlaps(after().enthalpy, before().temperature) ||
            overlaps(after().temperature, before().enthalpy) ||
            overlaps(after().temperature, before().temperature)) {
            throw std::invalid_argument(
                "the new arrays must not share memory with the old ones or with each other");
        }
    }

    [[nodiscard]] OldState before() const {
        return {static_cast<const double*>(enthalpy.data()),
                static_cast<const double*>(temperature.data())};
    }
    [[nodiscard]] NewState after() const {
        return {static_cast<double*>(enthalpy_out.data()),
                static_cast<double*>(temperature_out.data())};
    }

    InputArray enthalpy;
    InputArray temperature;
    OutputArray enthalpy_out;
    OutputArray temperature_out;

    // Whether one of the fields uses memory from `begin` to `end`.
    [[nodiscard]] bool touches(const double* begin, const double* end) const {
        for (const double* field : {before().enthalpy, before().temperature,
                                    static_cast<const double*>(after().enthalpy),
                                    static_cast<const double*>(after().temperature)}) {
            if (share_memory(begin, end, field, field + enthalpy.size())) {
                return true;
            }
        }
        return false;
    }

private:
    [[nodiscard]] bool overlaps(const double* a, const double* b) const {
        return share_memory(a, a + enthalpy.size(), b, b + enthalpy.size());
    }
};

double advance(const ConductionStep& step, nb::handle old_enthalpy, nb::handle old_temperature,
               nb::handle new_enthalpy, nb::handle new_temperature, double time_step_s,
               std::int64_t threads) {
    const Fields fields(step, old_enthalpy, old_temperature, new_enthalpy, new_temperature);
    const nb::gil_scoped_release release;
    return step.advance(fields.before(), fields.after(), time_step_s, threads);
}

std::array<std::size_t, 3> corner_argument(const nb::tuple& corner, const char* name) {
    const nb::tuple values = tuple_argument(corner, 3, name);
    std::array<std::size_t, 3> result{};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        // A negative index becomes a very large one, which is not in the grid.
        result[axis] = static_cast<std::size_t>(scalar_argument<std::int64_t>(values[axis], name));
    }
    return result;
}

// Advances the cells of a box, or with `around` the others.
template <bool around>
double advance_part(const ConductionStep& step, nb::handle old_enthalpy,
                    nb::handle old_temperature, nb::handle new_enthalpy,
                    nb::handle new_temperature, double time_step_s, const nb::tuple& box_lower,
                    const nb::tuple& box_upper, const nb::tuple& box_heat, std::int64_t threads) {
    const Fields fields(step, old_enthalpy, old_temperature, new_enthalpy, new_temperature);
    const CellBox box{corner_argument(box_lower, "box_lower"),
                      corner_argument(box_upper, "box_upper")};
    if (nb::len(box_heat) != 6) {
        throw std::invalid_argument("box_heat_j must have one entry for each side of the box");
    }
    std::array<OutputArray, 6> sides;
    std::array<InputArray, 6> inputs;
    std::array<const double*, 6> ends{};
    BoxHeat heat{};
    for (std::size_t side = 0; side < 6; ++side) {
        const nb::handle value = box_heat[side];
        if (value.is_none()) {
            continue;
        }
        const InputArray array = array_argument(value, "box_heat_j");
        if (array.dtype() != nb::dtype<double>()) {
            throw nb::type_error("box_heat_j must have the dtype float64");
        }
        const std::size_t first = side / 2 == 0 ? 1 : 0;
        const std::size_t second = side / 2 == 2 ? 1 : 2;
        if (array.ndim() != 2 || array.shape(0) != box.end[first] - box.begin[first] ||
            array.shape(1) != box.end[second] - box.begin[second] || !is_c_contiguous(array) ||
            reinterpret_cast<std::uintptr_t>(array.data()) % alignof(double) != 0) {
            throw std::invalid_argument(
                "every array of box_heat_j must be C-contiguous with one value for each face of "
                "its side of the box, got the shape " +
                shape_text(array));
        }
        if constexpr (around) {
            inputs[side] = array;
            // The core only reads them for the cells around the box.
            heat[side] = const_cast<double*>(static_cast<const double*>(array.data()));
        } else {
            if (!nb::try_cast(value, sides[side], false)) {
                throw std::invalid_argument("the arrays of box_heat_j must be writable");
            }
            heat[side] = static_cast<double*>(sides[side].data());
        }
        const double* const begin = heat[side];
        const double* const end = begin + array.size();
        bool is_shared = fields.touches(begin, end);
        for (std::size_t other = 0; other < side; ++other) {
            is_shared = is_shared || (heat[other] != nullptr &&
                                      share_memory(begin, end, heat[other], ends[other]));
        }
        if (is_shared) {
            throw std::invalid_argument(
                "the arrays of box_heat_j must not share memory with the fields or each other");
        }
        ends[side] = end;
    }
    const nb::gil_scoped_release release;
    if constexpr (around) {
        return step.advance_around(fields.before(), fields.after(), time_step_s, box, heat,
                                   threads);
    } else {
        return step.advance_box(fields.before(), fields.after(), time_step_s, box, heat, threads);
    }
}

// --- the filling of a mold ------------------------------------------------------------------

// The flow changes with every step, so one Python thread at a time can use it.
struct GuardedFlow {
    explicit GuardedFlow(const FillingInput& input) : flow(input) {}
    FillingFlow flow;
    std::mutex in_use;
    bool failed = false;  // in the middle of a step, so its values mean nothing

    void check() const {
        if (failed) {
            throw std::runtime_error("the calculation of the filling failed before; start again");
        }
    }
};

FillingNumbers filling_numbers(const nb::dict& values) {
    FillingNumbers numbers;
    std::size_t used = 0;
    const auto find = [&](const char* name) {
        ++used;
        if (!values.contains(name)) {
            throw std::invalid_argument(std::string("numbers has no ") + name);
        }
        return nb::object(values[name]);
    };
    const auto read = [&](const char* name, double& to) {
        to = number_argument(find(name), name);
        if (!(to > 0.0) || !std::isfinite(to)) {
            throw std::invalid_argument(std::string(name) + " must be positive and finite");
        }
    };
    const auto count = [&](const char* name, std::int64_t& to) {
        to = scalar_argument<std::int64_t>(find(name), name);
        if (to < 1 || to > 100) {
            throw std::invalid_argument(std::string(name) + " must be from 1 to 100");
        }
    };
    read("courant_number", numbers.courant_number);
    read("max_transport_courant_number", numbers.max_transport_courant_number);
    read("wave_step_factor", numbers.wave_step_factor);
    read("solved_fill", numbers.solved_fill);
    read("capped_fill", numbers.capped_fill);
    read("almost_full", numbers.almost_full);
    read("almost_empty", numbers.almost_empty);
    read("min_surface_distance", numbers.min_surface_distance);
    read("max_surface_distance", numbers.max_surface_distance);
    read("drop_end_fill", numbers.drop_end_fill);
    read("rounding_fill", numbers.rounding_fill);
    read("smallest_way", numbers.smallest_way);
    read("full_region_room", numbers.full_region_room);
    count("extrapolated_layers", numbers.extrapolated_layers);
    count("settle_passes", numbers.settle_passes);
    read("pressure_tolerance", numbers.pressure_tolerance);
    if (values.size() != used) {
        throw std::invalid_argument("numbers has a name that the scheme does not know");
    }
    return numbers;
}

// A C-contiguous array of three dimensions with this dtype, used in place.
template <typename T>
InputArray grid_argument(nb::handle value, const char* name, const char* dtype) {
    InputArray array = array_argument(value, name);
    if (array.dtype() != nb::dtype<T>()) {
        throw nb::type_error((std::string(name) + " must have the dtype " + dtype).c_str());
    }
    if (array.ndim() != 3 || !is_c_contiguous(array) ||
        reinterpret_cast<std::uintptr_t>(array.data()) % alignof(T) != 0) {
        throw std::invalid_argument(std::string(name) +
                                    " must be C-contiguous and aligned with three dimensions, "
                                    "got the shape " +
                                    shape_text(array));
    }
    return array;
}

std::array<double, 3> vector_argument(const nb::tuple& values, const char* name) {
    if (values.size() != 3) {
        throw std::invalid_argument(std::string(name) + " must have three values");
    }
    std::array<double, 3> result{};
    for (std::size_t a = 0; a < 3; ++a) {
        result[a] = number_argument(values[a], name);
        if (!std::isfinite(result[a])) {
            throw std::invalid_argument(std::string(name) + " must be finite");
        }
    }
    return result;
}

void init_filling_flow(nb::pointer_and_handle<GuardedFlow> self, nb::handle open_cells,
                       nb::handle inlet_cells, nb::handle fill, double voxel_size_m,
                       const nb::tuple& gravity, const nb::tuple& inlet_velocity,
                       double inlet_stop_time_s, const nb::dict& numbers) {
    const InputArray open = grid_argument<std::uint8_t>(open_cells, "open_cells", "uint8");
    const InputArray inlet = grid_argument<std::uint8_t>(inlet_cells, "inlet_cells", "uint8");
    const InputArray start = grid_argument<double>(fill, "initial_fill", "float64");
    FillingInput input;
    input.shape = {open.shape(0), open.shape(1), open.shape(2)};
    for (std::size_t a = 0; a < 3; ++a) {
        if (inlet.shape(a) != open.shape(a) || start.shape(a) != open.shape(a)) {
            throw std::invalid_argument("the arrays must have the same shape");
        }
    }
    input.open = static_cast<const std::uint8_t*>(open.data());
    input.inlet = static_cast<const std::uint8_t*>(inlet.data());
    input.fill = static_cast<const double*>(start.data());
    for (std::size_t c = 0; c < open.size(); ++c) {
        if (input.open[c] != 0 && input.inlet[c] != 0) {
            throw std::invalid_argument("a cell cannot be open and an inlet");
        }
        if (!(input.fill[c] >= 0.0 && input.fill[c] <= 1.0)) {
            throw std::invalid_argument("initial_fill must be from 0 to 1");
        }
    }
    if (!(voxel_size_m > 0.0) || !std::isfinite(voxel_size_m)) {
        throw std::invalid_argument("voxel_size_m must be positive and finite");
    }
    if (std::isnan(inlet_stop_time_s)) {
        throw std::invalid_argument("inlet_stop_time_s must be a number");
    }
    input.voxel_m = voxel_size_m;
    input.gravity = vector_argument(gravity, "gravity_m_per_s2");
    input.inlet_velocity = vector_argument(inlet_velocity, "inlet_velocity_m_per_s");
    input.inlet_stop_time_s = inlet_stop_time_s;
    input.numbers = filling_numbers(numbers);
    if (nb::inst_ready(self.h)) {
        throw nb::type_error("this FillingFlow was initialized by another thread");
    }
    new (self.p) GuardedFlow(input);
}

bool advance_filling(GuardedFlow& guarded, double time_s, std::int64_t max_steps,
                     std::int64_t threads) {
    const nb::gil_scoped_release release;
    const std::scoped_lock lock(guarded.in_use);
    guarded.check();
    try {
        return guarded.flow.advance(time_s, max_steps, threads);
    } catch (const std::invalid_argument&) {
        throw;  // before anything was changed
    } catch (...) {
        guarded.failed = true;
        throw;
    }
}

// One of the copy functions of the flow, as a new NumPy array.
template <std::size_t Parts>
nb::object filling_field(GuardedFlow& guarded, void (FillingFlow::*copy)(double*) const) {
    const auto& shape = guarded.flow.shape();
    auto values = std::make_unique<double[]>(shape[0] * shape[1] * shape[2] * Parts);
    {
        const nb::gil_scoped_release release;
        const std::scoped_lock lock(guarded.in_use);
        guarded.check();
        (guarded.flow.*copy)(values.get());
    }
    double* data = values.get();
    const nb::capsule owner(values.release(),
                            [](void* p) noexcept { delete[] static_cast<double*>(p); });
    const std::size_t dimensions[4]{shape[0], shape[1], shape[2], Parts};
    return nb::cast(nb::ndarray<nb::numpy, double>(data, Parts == 1 ? 3 : 4, dimensions, owner));
}

nb::dict filling_progress(GuardedFlow& guarded) {
    std::unique_lock lock(guarded.in_use, std::defer_lock);
    {
        const nb::gil_scoped_release release;  // another thread may hold the lock for long
        lock.lock();
    }
    const FillingFlow& flow = guarded.flow;
    nb::dict result;
    result["time_s"] = flow.time_s();
    result["steps"] = flow.steps();
    result["inflow_cells"] = flow.inflow_cells();
    result["rounded_cells"] = flow.rounded_cells();
    if (std::isnan(flow.full_time_s())) {
        result["full_time_s"] = nb::none();
    } else {
        result["full_time_s"] = flow.full_time_s();
    }
    result["pressure_cycles"] = flow.pressure_cycles();
    result["pressure_solutions"] = flow.pressure_solutions();
    result["bytes"] = flow.bytes();
    return result;
}

// --- the pieces of triangles in grid columns ----------------------------------------------

// An array of exactly this type, used in place while the caller waits.
template <typename T>
InputArray plain_array(nb::handle value, const char* name, const char* dtype,
                       const std::vector<std::size_t>& shape) {
    InputArray array = array_argument(value, name);
    if (array.dtype() != nb::dtype<T>()) {
        throw nb::type_error((std::string(name) + " must have the dtype " + dtype).c_str());
    }
    bool same = array.ndim() == shape.size();
    for (std::size_t axis = 0; same && axis < shape.size(); ++axis) {
        same = array.shape(axis) == shape[axis];
    }
    if (!same) {
        throw std::invalid_argument(std::string(name) + " has the wrong shape " +
                                    shape_text(array));
    }
    if (array.size() != 0 &&
        (!is_c_contiguous(array) ||
         reinterpret_cast<std::uintptr_t>(array.data()) % alignof(T) != 0)) {
        throw std::invalid_argument(std::string(name) + " must be C-contiguous and aligned");
    }
    return array;
}

void init_column_pieces(ColumnPieces* self, nb::handle triangles, nb::handle column_x,
                        nb::handle column_y, double band_x, double band_y) {
    const InputArray given = array_argument(triangles, "triangles");
    const std::size_t count = given.ndim() > 0 ? given.shape(0) : 0;
    const InputArray corners =
        plain_array<double>(triangles, "triangles", "float64", {count, 3, 3});
    const InputArray x = plain_array<std::int64_t>(column_x, "column_x", "int64", {count});
    const InputArray y = plain_array<std::int64_t>(column_y, "column_y", "int64", {count});
    new (self) ColumnPieces({static_cast<const double*>(corners.data()),
                             static_cast<const std::int64_t*>(x.data()),
                             static_cast<const std::int64_t*>(y.data()), count},
                            band_x, band_y);
}

template <typename Result, typename T>
ResultArray<Result> copied(const std::vector<T>& values) {
    std::unique_ptr<Result[]> buffer(new Result[values.size()]);
    std::copy(values.begin(), values.end(), buffer.get());
    return to_numpy(std::move(buffer), values.size());
}

nb::tuple piece_area_and_moment(const ColumnPieces& pieces, nb::handle reference) {
    const InputArray array =
        plain_array<double>(reference, "reference", "float64", {pieces.size()});
    std::unique_ptr<double[]> area(new double[pieces.size()]);
    std::unique_ptr<double[]> moment(new double[pieces.size()]);
    pieces.area_and_moment(static_cast<const double*>(array.data()), area.get(), moment.get());
    return nb::make_tuple(to_numpy(std::move(area), pieces.size()),
                          to_numpy(std::move(moment), pieces.size()));
}

ResultArray<double> piece_moment_below(const ColumnPieces& pieces, nb::handle piece,
                                       nb::handle plane) {
    const std::size_t count = array_argument(piece, "piece").size();
    const InputArray index = plain_array<std::int64_t>(piece, "piece", "int64", {count});
    const InputArray height = plain_array<double>(plane, "plane", "float64", {count});
    std::unique_ptr<double[]> moment(new double[count]);
    pieces.moment_below(static_cast<const std::int64_t*>(index.data()),
                        static_cast<const double*>(height.data()), count, moment.get());
    return to_numpy(std::move(moment), count);
}

// --- the basins of a distance field -------------------------------------------------------

using mrfoundry::native::BasinPass;
using mrfoundry::native::GridShape;
using mrfoundry::native::kNeighbors;

// The shape of an array with three axes.
GridShape grid_shape(nb::handle value, const char* name) {
    const InputArray array = array_argument(value, name);
    if (array.ndim() != 3) {
        throw std::invalid_argument(std::string(name) + " must have three axes, got the shape " +
                                    shape_text(array));
    }
    return {array.shape(0), array.shape(1), array.shape(2)};
}

// --- the distance query on a grid ---------------------------------------------------------

nb::tuple nearest_in_grid(const TriangleBvh& bvh, nb::handle mask, nb::handle x_m, nb::handle y_m,
                          nb::handle z_m, double least_m, std::int64_t threads) {
    const std::array<InputArray, 3> centers{array_argument(x_m, "x_m"), array_argument(y_m, "y_m"),
                                            array_argument(z_m, "z_m")};
    mrfoundry::native::GridView grid;
    constexpr std::array<const char*, 3> kNames{"x_m", "y_m", "z_m"};
    const std::array<nb::handle, 3> given{x_m, y_m, z_m};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        grid.shape[axis] = centers[axis].size();
        grid.center[axis] = static_cast<const double*>(
            plain_array<double>(given[axis], kNames[axis], "float64", {grid.shape[axis]}).data());
    }
    const std::size_t cells = grid.shape[0] * grid.shape[1] * grid.shape[2];
    grid.mask = static_cast<const bool*>(
        plain_array<bool>(mask, "mask", "bool", {grid.shape.begin(), grid.shape.end()}).data());
    if (!(least_m >= 0.0 && least_m <= std::numeric_limits<float>::max())) {
        throw std::invalid_argument("least_m must be from 0 to the largest float32");
    }
    std::unique_ptr<float[]> distance(new float[cells]);
    std::unique_ptr<std::int32_t[]> triangle(new std::int32_t[cells]);
    {
        const nb::gil_scoped_release release;
        std::fill_n(triangle.get(), cells, std::int32_t{-1});
        std::fill_n(distance.get(), cells, 0.0F);
        bvh.nearest_in_grid(grid, threads, static_cast<float>(least_m), distance.get(),
                            triangle.get());
    }
    return nb::make_tuple(to_numpy(std::move(distance), cells),
                          to_numpy(std::move(triangle), cells));
}

ResultArray<std::uint8_t> steepest_ascent(nb::handle values_m, nb::handle mask, nb::handle bodies,
                                          nb::handle distances_m, std::int64_t threads) {
    const std::size_t workers = mrfoundry::native::checked_threads(threads);
    const GridShape shape = grid_shape(mask, "mask");
    const std::vector<std::size_t> axes{shape.x, shape.y, shape.z};
    const InputArray inside = plain_array<bool>(mask, "mask", "bool", axes);
    const InputArray values = plain_array<double>(values_m, "values_m", "float64", axes);
    const InputArray lengths =
        plain_array<double>(distances_m, "distances_m", "float64", {kNeighbors});
    InputArray body;
    if (!bodies.is_none()) {
        body = plain_array<std::int32_t>(bodies, "bodies", "int32", axes);
    }
    std::array<double, kNeighbors> distances{};
    std::copy_n(static_cast<const double*>(lengths.data()), kNeighbors, distances.begin());

    const auto* cells = static_cast<const unsigned char*>(inside.data());
    std::unique_ptr<std::uint8_t[]> codes;
    std::size_t count = 0;
    {
        const nb::gil_scoped_release release;
        count = static_cast<std::size_t>(std::count_if(
            cells, cells + shape.cells(), [](unsigned char cell) { return cell != 0; }));
        codes.reset(new std::uint8_t[count]);
        mrfoundry::native::steepest_ascent(
            shape, static_cast<const double*>(values.data()), cells,
            bodies.is_none() ? nullptr : static_cast<const std::int32_t*>(body.data()), distances,
            workers, codes.get());
    }
    return to_numpy(std::move(codes), count);
}

nb::tuple basin_passes(nb::handle basins, nb::handle values_m, std::int64_t threads) {
    const std::size_t workers = mrfoundry::native::checked_threads(threads);
    const GridShape shape = grid_shape(basins, "basins");
    const std::vector<std::size_t> axes{shape.x, shape.y, shape.z};
    const InputArray basin = plain_array<std::int32_t>(basins, "basins", "int32", axes);
    const InputArray values = plain_array<double>(values_m, "values_m", "float64", axes);
    std::vector<BasinPass> passes;
    {
        const nb::gil_scoped_release release;
        passes = mrfoundry::native::basin_passes(shape,
                                                 static_cast<const std::int32_t*>(basin.data()),
                                                 static_cast<const double*>(values.data()), workers);
    }
    std::unique_ptr<std::int64_t[]> first(new std::int64_t[passes.size()]);
    std::unique_ptr<std::int64_t[]> second(new std::int64_t[passes.size()]);
    std::unique_ptr<double[]> value(new double[passes.size()]);
    for (std::size_t i = 0; i < passes.size(); ++i) {
        first[i] = passes[i].first;
        second[i] = passes[i].second;
        value[i] = passes[i].value;
    }
    return nb::make_tuple(to_numpy(std::move(first), passes.size()),
                          to_numpy(std::move(second), passes.size()),
                          to_numpy(std::move(value), passes.size()));
}

ResultArray<std::int32_t> basins_of_ways(nb::handle next) {
    const InputArray array = array_argument(next, "next");
    const std::size_t count = array.size();
    std::unique_ptr<std::int32_t[]> basins(new std::int32_t[count]);
    const auto follow = [&]<typename Index>(const InputArray& ways, Index) {
        const nb::gil_scoped_release release;
        mrfoundry::native::basins_of_ways(static_cast<const Index*>(ways.data()), count,
                                          basins.get());
    };
    if (array.dtype() == nb::dtype<std::int32_t>()) {
        follow(plain_array<std::int32_t>(next, "next", "int32", {count}), std::int32_t{});
    } else {
        follow(plain_array<std::int64_t>(next, "next", "int32 or int64", {count}), std::int64_t{});
    }
    return to_numpy(std::move(basins), count);
}

// --- the order of filling -----------------------------------------------------------------

nb::tuple fill_order(nb::handle metal, nb::handle inlets, nb::handle shares) {
    const GridShape shape = grid_shape(metal, "metal");
    const InputArray inside = plain_array<bool>(metal, "metal", "bool", {shape.x, shape.y, shape.z});
    const std::size_t count = array_argument(inlets, "inlets").size();
    const InputArray cells = plain_array<std::int64_t>(inlets, "inlets", "int64", {count});
    const InputArray parts = plain_array<double>(shares, "shares", "float64", {count});
    if (shape.cells() > static_cast<std::size_t>(std::numeric_limits<std::int32_t>::max())) {
        throw std::invalid_argument("metal must have fewer than 2^31 cells");
    }
    const auto* is_metal = static_cast<const unsigned char*>(inside.data());
    const auto* cell = static_cast<const std::int64_t*>(cells.data());
    const auto* part = static_cast<const double*>(parts.data());
    double sum = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        if (cell[i] < 0 || static_cast<std::size_t>(cell[i]) >= shape.cells() ||
            is_metal[cell[i]] == 0) {
            throw std::invalid_argument("every inlet must be a cell of the metal");
        }
        if (!(part[i] > 0.0)) throw std::invalid_argument("shares must be positive");
        sum += part[i];
    }
    if (!(std::abs(sum - 1.0) <= 1e-9)) {
        throw std::invalid_argument("shares must add up to 1");
    }
    std::unique_ptr<double[]> reached;
    mrfoundry::native::FillSummary summary;
    {
        const nb::gil_scoped_release release;
        reached.reset(new double[shape.cells()]);
        summary = mrfoundry::native::fill_order(shape, is_metal, {cell, cell + count},
                                                {part, part + count}, reached.get());
    }
    return nb::make_tuple(to_numpy(std::move(reached), shape.cells()), summary.largest_fall,
                          summary.refused);
}

// --- the thick part of a feeding zone ------------------------------------------------------

ResultArray<std::uint8_t> cover_with_spheres(nb::handle level, nb::handle radii_m,
                                             nb::handle spacing_m, double doubt,
                                             std::int64_t threads) {
    const std::size_t workers = mrfoundry::native::checked_threads(threads);
    const GridShape shape = grid_shape(level, "level");
    const InputArray levels =
        plain_array<std::uint8_t>(level, "level", "uint8", {shape.x, shape.y, shape.z});
    const std::size_t count = array_argument(radii_m, "radii_m").size();
    const InputArray radii = plain_array<double>(radii_m, "radii_m", "float64", {count});
    const InputArray spacing = plain_array<double>(spacing_m, "spacing_m", "float64", {3});
    const auto positive = [](double value) { return value > 0.0 && std::isfinite(value); };
    const auto* radius = static_cast<const double*>(radii.data());
    const auto* edge = static_cast<const double*>(spacing.data());
    if (!std::all_of(radius, radius + count, positive) || !std::all_of(edge, edge + 3, positive)) {
        throw std::invalid_argument("radii_m and spacing_m must be positive and finite");
    }
    if (!(doubt >= 0.0 && doubt < 1.0)) {
        throw std::invalid_argument("doubt must be at least 0 and less than 1");
    }
    const auto* centers = static_cast<const std::uint8_t*>(levels.data());
    std::unique_ptr<std::uint8_t[]> covered;
    {
        const nb::gil_scoped_release release;
        if (std::any_of(centers, centers + shape.cells(),
                        [count](std::uint8_t here) { return here > count; })) {
            throw std::invalid_argument("level must not be above the number of radii");
        }
        covered.reset(new std::uint8_t[shape.cells()]);
        mrfoundry::native::cover_with_spheres(shape, centers, {radius, radius + count},
                                              {edge[0], edge[1], edge[2]}, doubt, workers,
                                              covered.get());
    }
    return to_numpy(std::move(covered), shape.cells());
}

ResultArray<std::uint8_t> climb_to_covered(nb::handle values_m, nb::handle mask, nb::handle codes,
                                           nb::handle distances_m, double least_slope,
                                           nb::handle covered) {
    const GridShape shape = grid_shape(mask, "mask");
    const std::vector<std::size_t> axes{shape.x, shape.y, shape.z};
    const InputArray inside = plain_array<bool>(mask, "mask", "bool", axes);
    const InputArray values = plain_array<double>(values_m, "values_m", "float64", axes);
    const InputArray start = plain_array<std::uint8_t>(covered, "covered", "uint8", axes);
    const InputArray lengths =
        plain_array<double>(distances_m, "distances_m", "float64", {kNeighbors});
    std::array<double, kNeighbors> distances{};
    std::copy_n(static_cast<const double*>(lengths.data()), kNeighbors, distances.begin());
    const auto* cells = static_cast<const unsigned char*>(inside.data());
    const auto count = static_cast<std::size_t>(std::count_if(
        cells, cells + shape.cells(), [](unsigned char cell) { return cell != 0; }));
    const InputArray code = plain_array<std::uint8_t>(codes, "codes", "uint8", {count});
    std::unique_ptr<std::uint8_t[]> ends;
    {
        const nb::gil_scoped_release release;
        ends.reset(new std::uint8_t[shape.cells()]);
        std::copy_n(static_cast<const std::uint8_t*>(start.data()), shape.cells(), ends.get());
        mrfoundry::native::climb_to_covered(shape, static_cast<const double*>(values.data()), cells,
                                            static_cast<const std::uint8_t*>(code.data()),
                                            distances, least_slope, ends.get());
    }
    return to_numpy(std::move(ends), shape.cells());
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
             "the face array.")
        .def("nearest_in_grid", &nearest_in_grid, nb::arg("mask"), nb::arg("x_m"), nb::arg("y_m"),
             nb::arg("z_m"), nb::kw_only(), nb::arg("least_m") = 0.0, nb::arg("threads") = 1,
             "Return (distance_m, triangle) for every cell of a grid: float32 distances and int32 "
             "rows of the face array.");
    nb::class_<GuardedFlow>(m, "FillingFlow",
                            "Flow of a liquid with a free surface into a mold on a grid.")
        .def("__init__", &init_filling_flow, nb::arg("open_cells"), nb::arg("inlet_cells"),
             nb::arg("initial_fill"), nb::arg("voxel_size_m"), nb::arg("gravity_m_per_s2"),
             nb::arg("inlet_velocity_m_per_s"), nb::arg("inlet_stop_time_s"), nb::arg("numbers"))
        .def("advance", &advance_filling, nb::arg("time_s"), nb::kw_only(),
             nb::arg("max_steps"), nb::arg("threads") = 1,
             "Go on to the time, or by max_steps steps; return whether the time was reached.")
        .def("progress", &filling_progress, "Time, steps and sums of the run.")
        .def("fill",
             [](GuardedFlow& flow) { return filling_field<1>(flow, &FillingFlow::copy_fill); })
        .def("velocity_m_per_s",
             [](GuardedFlow& flow) { return filling_field<3>(flow, &FillingFlow::copy_velocity); })
        .def("pressure_over_density_m2_per_s2", [](GuardedFlow& flow) {
            return filling_field<1>(flow, &FillingFlow::copy_pressure_over_density);
        });
    nb::class_<ConductionStep>(m, "ConductionStep",
                               "One explicit step of heat conduction on a grid of cells.")
        .def("__init__", &init_conduction_step, nb::arg("material_ids"), nb::arg("spacing_m"),
             nb::arg("materials"), nb::arg("contact_resistance_m2_k_per_w"),
             nb::arg("outer_faces"), nb::arg("own_contacts") = nb::list(),
             nb::arg("contents") = nb::none())
        .def("advance", &advance, nb::arg("old_enthalpy_j_per_m3"), nb::arg("old_temperature_k"),
             nb::arg("new_enthalpy_j_per_m3"), nb::arg("new_temperature_k"),
             nb::arg("time_step_s"), nb::kw_only(), nb::arg("threads") = 1,
             "Write the state one step later into the new arrays and return the heat in J that "
             "entered through the outer faces.")
        .def("advance_box", &advance_part<false>, nb::arg("old_enthalpy_j_per_m3"),
             nb::arg("old_temperature_k"), nb::arg("new_enthalpy_j_per_m3"),
             nb::arg("new_temperature_k"), nb::arg("time_step_s"), nb::arg("box_lower"),
             nb::arg("box_upper"), nb::arg("box_heat_j"), nb::kw_only(), nb::arg("threads") = 1,
             "The same for the cells of a box alone; adds the heat through its sides to "
             "box_heat_j.")
        .def("advance_around", &advance_part<true>, nb::arg("old_enthalpy_j_per_m3"),
             nb::arg("old_temperature_k"), nb::arg("new_enthalpy_j_per_m3"),
             nb::arg("new_temperature_k"), nb::arg("time_step_s"), nb::arg("box_lower"),
             nb::arg("box_upper"), nb::arg("box_heat_j"), nb::kw_only(), nb::arg("threads") = 1,
             "The same for the cells outside a box, which take box_heat_j through its sides.");
    nb::class_<ColumnPieces>(m, "ColumnPieces",
                             "The pieces of triangles in the columns of a voxel grid.")
        .def("__init__", &init_column_pieces, nb::arg("triangles"), nb::arg("column_x"),
             nb::arg("column_y"), nb::arg("band_x"), nb::arg("band_y"))
        .def_prop_ro(
            "triangle",
            [](const ColumnPieces& self) { return copied<std::int64_t>(self.triangle()); },
            nb::rv_policy::automatic,
            "The row of the triangle that each piece is a part of, int64.")
        .def_prop_ro(
            "lowest", [](const ColumnPieces& self) { return copied<double>(self.lowest()); },
            nb::rv_policy::automatic, "The smallest z of each piece.")
        .def_prop_ro(
            "highest", [](const ColumnPieces& self) { return copied<double>(self.highest()); },
            nb::rv_policy::automatic, "The largest z of each piece.")
        .def_prop_ro(
            "at_side", [](const ColumnPieces& self) { return copied<bool>(self.at_side()); },
            nb::rv_policy::automatic,
            "Whether each piece lies within the band of one side plane of its column.")
        .def("area_and_moment", &piece_area_and_moment, nb::arg("reference"),
             "Return the signed projected area of every piece and the integral of z - reference.")
        .def("moment_below", &piece_moment_below, nb::arg("piece"), nb::arg("plane"),
             "Return the integral of z - plane over the part of the piece below each plane.");
    m.def("steepest_ascent", &steepest_ascent, nb::arg("values_m"), nb::arg("mask"),
          nb::arg("bodies").none(), nb::arg("distances_m"), nb::kw_only(), nb::arg("threads") = 1,
          "Return for every voxel of the mask the number of the neighbor to which the values rise "
          "most steeply, 255 where none is higher.");
    m.def("basin_passes", &basin_passes, nb::arg("basins"), nb::arg("values_m"), nb::kw_only(),
          nb::arg("threads") = 1,
          "Return (first, second, value) with the highest pass between every two basins that "
          "touch.");
    m.def("basins_of_ways", &basins_of_ways, nb::arg("next"),
          "Return for every voxel the number of the end of its way.");
    m.def("fill_order", &fill_order, nb::arg("metal"), nb::arg("inlets"), nb::arg("shares"),
          "Return (reached, largest_fall, refused): the metal poured, in cells, when the level "
          "stands at the middle of each cell, the largest fall in layers, and the metal that found "
          "no room. The first axis of metal is the height, the lowest layer first.");
    m.def("cover_with_spheres", &cover_with_spheres, nb::arg("level"), nb::arg("radii_m"),
          nb::arg("spacing_m"), nb::arg("doubt"), nb::kw_only(), nb::arg("threads") = 1,
          "Return for every voxel whether a sphere holds its center: 0 no, 2 in doubt, 3 yes.");
    m.def("climb_to_covered", &climb_to_covered, nb::arg("values_m"), nb::arg("mask"),
          nb::arg("codes"), nb::arg("distances_m"), nb::arg("least_slope"), nb::arg("covered"),
          "Return for every voxel what its steepest ascent meets: 0 nothing, 2 a voxel in doubt, "
          "3 a covered one.");
    m.attr("cpp_standard") = kCppStandard;
}
