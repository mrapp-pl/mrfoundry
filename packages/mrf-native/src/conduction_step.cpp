// The conduction step of conduction_step.hpp.
//
// The step is the one of mrfoundry.solid.update_step.NumpyUpdateStep, and every value is computed
// by the same operations in the same order. IEEE 754 fixes the result of each of them, so the new
// enthalpies and temperatures have the same bits (mrfoundry.solid.native_step says where that
// ends). It needs arithmetic rounded to nearest and no fused multiply-add: that is off by
// CMakeLists.txt for GCC and Clang, and by the pragma below for MSVC.
//
// Order of the work. The grid is cut into blocks of planes of equal x. A thread goes through its
// block plane by plane and row by row, and keeps the conductivities of two planes and the heat
// through the x faces between them. All other work arrays are rows, which stay in the cache.
//
// Balance. The heat through a face is a function of the cell on its lower side and the one on
// its upper side, in this order (face_heat). It is added to the lower cell and subtracted from
// the upper one. Within a block it is computed once. The faces between two blocks are computed
// twice, once by each block, from the same arrays by the same function with the same order of
// the two cells, so both get the same bits, and what one block adds the other subtracts.
//
// Threads. A block writes only its own cells, and what it writes depends on `before` alone. The
// heat through the outer faces is summed per plane, and the planes are summed in their order. So
// nothing depends on the cut into blocks or on the threads.

#include "conduction_step.hpp"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <cstdio>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>

#include "parallel_blocks.hpp"

#if defined(__FAST_MATH__) || defined(_M_FP_FAST)
#error "conduction_step.cpp relies on IEEE 754 arithmetic; do not build it with fast-math"
#endif

#if defined(_MSC_VER)
#pragma fp_contract(off)
#endif

namespace mrfoundry::native {

namespace {

static_assert(std::numeric_limits<double>::is_iec559);
static_assert(FLT_EVAL_METHOD == 0, "double expressions must be evaluated in double");

constexpr double kInfinity = std::numeric_limits<double>::infinity();
constexpr std::size_t kNone = std::numeric_limits<std::size_t>::max();

// Settings of the work split. They change the speed, never the result. A thread takes longer to
// start than a small block takes to compute. More blocks than threads even out their load, but
// every block computes the conductivities of two planes that its neighbors compute as well.
constexpr std::size_t kMinCellsPerThread = 4096;
constexpr std::size_t kBlocksPerThread = 4;

[[noreturn]] void refuse(const std::string& message) { throw std::invalid_argument(message); }

void require(bool condition, const std::string& message) {
    if (!condition) {
        refuse(message);
    }
}

std::string number(double value) {
    std::array<char, 40> text{};
    std::snprintf(text.data(), text.size(), "%.17g", value);
    return text.data();
}

bool all_finite(const std::vector<double>& values) {
    return std::all_of(values.begin(), values.end(), [](double v) { return std::isfinite(v); });
}

// The segment [node, next node) that holds `at`; the last node belongs to the last segment.
// `at` must lie within the nodes. `guess` is any segment: neighbors are mostly in the same one.
std::size_t segment_of(const std::vector<double>& nodes, double at, std::size_t guess) noexcept {
    if (guess + 1 < nodes.size() && nodes[guess] <= at && at < nodes[guess + 1]) {
        return guess;
    }
    const auto after = std::upper_bound(nodes.begin(), nodes.end(), at);
    const auto segment = static_cast<std::size_t>(after - nodes.begin()) - 1;
    return std::min(segment, nodes.size() - 2);
}

// A sum that carries the rounding error of every addition along and adds it at the end. Its own
// error is about one rounding of the result, however many values there are.
class CompensatedSum {
public:
    void add(double value) noexcept {
        const double next = total_ + value;
        lost_ += std::abs(total_) >= std::abs(value) ? (total_ - next) + value
                                                     : (value - next) + total_;
        total_ = next;
    }
    [[nodiscard]] double value() const noexcept { return total_ + lost_; }

private:
    double total_ = 0.0;
    double lost_ = 0.0;
};

}  // namespace

ConductionStep::ConductionStep(const std::array<std::size_t, 3>& grid_shape,
                               const std::uint8_t* material_ids,
                               const std::array<double, 3>& spacing,
                               const std::vector<MaterialCurves>& materials,
                               std::vector<double> contact_resistance, std::size_t contact_size,
                               const std::vector<OuterFaceGroup>& outer_faces)
    : shape_(grid_shape),
      plane_cells_(grid_shape[1] * grid_shape[2]),
      cells_(grid_shape[0] * plane_cells_),
      material_ids_(material_ids, material_ids + cells_),
      volume_(spacing[0] * spacing[1] * spacing[2]),
      contact_resistance_(std::move(contact_resistance)),
      contact_size_(contact_size) {
    require(cells_ > 0, "material_ids must hold at least one cell");
    for (std::size_t axis = 0; axis < 3; ++axis) {
        area_[axis] = volume_ / spacing[axis];
        half_width_[axis] = spacing[axis] / 2.0;
        require(std::isfinite(spacing[axis]) && spacing[axis] > 0.0 &&
                    std::isnormal(volume_) && std::isnormal(area_[axis]),
                "spacing_m must be three positive lengths whose product is a normal number");
    }
    for (const MaterialCurves& curves : materials) {
        add_material(curves);
    }
    for (std::size_t row = 0; row < contact_size_; ++row) {
        for (std::size_t column = 0; column < contact_size_; ++column) {
            const double value = contact_resistance_[row * contact_size_ + column];
            require(value >= 0.0 && value == contact_resistance_[column * contact_size_ + row],
                    "contact_resistance must be symmetric, without NaN or negative values");
            require((row > 0 && column > 0) || value == kInfinity,
                    "contact_resistance must be infinite for material ID 0");
        }
    }
    for (std::size_t cell = 0; cell < cells_; ++cell) {
        const std::uint8_t id = material_ids_[cell];
        if (id >= contact_size_ || (id != 0 && materials_[id].node_temperature.empty())) {
            refuse("material_ids has the ID " + std::to_string(id) + " at " + where(cell) +
                   ", which has no curves or no contact resistance");
        }
    }
    add_outer_faces(outer_faces);
}

void ConductionStep::add_material(const MaterialCurves& curves) {
    const std::string name = "material ID " + std::to_string(curves.material_id);
    require(curves.material_id >= 1 && curves.material_id <= 255,
            name + " is outside 1 to 255");
    Material& material = materials_[static_cast<std::size_t>(curves.material_id)];
    require(material.node_temperature.empty(), name + " is given twice");

    const std::size_t nodes = curves.node_temperature.size();
    require(nodes >= 2 && curves.node_enthalpy.size() == nodes &&
                curves.linear.size() == nodes - 1 && curves.quadratic.size() == nodes - 1,
            name + ": the enthalpy curve needs two or more nodes and one segment between each two");
    require(all_finite(curves.node_temperature) && all_finite(curves.node_enthalpy) &&
                std::is_sorted(curves.node_temperature.begin(), curves.node_temperature.end()) &&
                std::is_sorted(curves.node_enthalpy.begin(), curves.node_enthalpy.end()),
            name + ": the nodes of the enthalpy curve must be finite and must not decrease");
    require(std::isfinite(curves.enthalpy_rounding) && curves.enthalpy_rounding >= 0.0,
            name + ": the enthalpy rounding must be finite and not negative");
    material.curvature.resize(nodes - 1);
    for (std::size_t i = 0; i + 1 < nodes; ++i) {
        material.curvature[i] = curves.quadratic[i] / curves.linear[i];
        require(std::isfinite(curves.linear[i]) && curves.linear[i] > 0.0 &&
                    std::isfinite(material.curvature[i]),
                name + ": every segment of the enthalpy curve must rise");
    }

    const std::size_t points = curves.conductivity_temperature.size();
    require(points >= 1 && curves.conductivity.size() == points,
            name + ": the conductivity needs one or more points");
    require(all_finite(curves.conductivity_temperature) && all_finite(curves.conductivity) &&
                std::all_of(curves.conductivity.begin(), curves.conductivity.end(),
                            [](double value) { return value > 0.0; }),
            name + ": the conductivity must be positive and finite");
    material.conductivity_slope.resize(points - 1);
    for (std::size_t i = 0; i + 1 < points; ++i) {
        const double width =
            curves.conductivity_temperature[i + 1] - curves.conductivity_temperature[i];
        material.conductivity_slope[i] =
            (curves.conductivity[i + 1] - curves.conductivity[i]) / width;
        require(width > 0.0 && std::isfinite(material.conductivity_slope[i]),
                name + ": the temperatures of the conductivity must increase");
    }

    material.node_enthalpy = curves.node_enthalpy;
    material.linear = curves.linear;
    material.lowest_enthalpy = curves.node_enthalpy.front() - curves.enthalpy_rounding;
    material.highest_enthalpy = curves.node_enthalpy.back() + curves.enthalpy_rounding;
    material.conductivity_temperature = curves.conductivity_temperature;
    material.conductivity = curves.conductivity;
    material.node_temperature = curves.node_temperature;
}

void ConductionStep::add_outer_faces(const std::vector<OuterFaceGroup>& groups) {
    std::size_t count = 0;
    for (const OuterFaceGroup& group : groups) {
        require(group.axis >= 0 && group.axis <= 2, "the axis of outer faces must be 0, 1 or 2");
        require(std::isfinite(group.temperature), "the temperature of outer faces must be finite");
        require(group.resistance >= 0.0, "the resistance of outer faces must not be negative");
        const auto axis = static_cast<std::size_t>(group.axis);
        face_groups_.push_back(
            {area_[axis], 2.0 * half_width_[axis], group.temperature, group.resistance});
        count += group.cells.size();
    }
    outer_faces_.reserve(count);
    for (std::size_t group = 0; group < groups.size(); ++group) {
        for (const std::int64_t index : groups[group].cells) {
            // A negative index becomes a very large one.
            const auto cell = static_cast<std::size_t>(index);
            require(index >= 0 && cell < cells_ && material_ids_[cell] != 0,
                    "an outer face has the cell " + std::to_string(index) +
                        ", which is not in the domain");
            outer_faces_.push_back({cell, group});
        }
    }
    const auto order = [](const OuterFace& face) { return std::pair(face.cell, face.group); };
    std::sort(outer_faces_.begin(), outer_faces_.end(),
              [&](const OuterFace& a, const OuterFace& b) { return order(a) < order(b); });
    const auto twice = std::adjacent_find(
        outer_faces_.begin(), outer_faces_.end(),
        [&](const OuterFace& a, const OuterFace& b) { return order(a) == order(b); });
    if (twice != outer_faces_.end()) {
        refuse("a group of outer faces has the cell " + std::to_string(twice->cell) + " twice");
    }
    plane_first_face_.resize(shape_[0] + 1);
    std::size_t face = 0;
    for (std::size_t x = 0; x <= shape_[0]; ++x) {
        while (face < outer_faces_.size() && outer_faces_[face].cell < x * plane_cells_) {
            ++face;
        }
        plane_first_face_[x] = face;
    }
}

ConductionStep::Workspace ConductionStep::make_workspace() const {
    const std::vector<double> plane(plane_cells_);
    const std::vector<double> row(shape_[2]);
    return {plane, plane, plane, row, row, row, row, row, row};
}

std::string ConductionStep::where(std::size_t cell) const {
    const std::size_t in_plane = cell % plane_cells_;
    return "cell (" + std::to_string(cell / plane_cells_) + ", " +
           std::to_string(in_plane / shape_[2]) + ", " + std::to_string(in_plane % shape_[2]) + ")";
}

// The first cell from `begin` to `end` - 1 in the domain whose value is not finite, or kNone.
std::size_t ConductionStep::first_not_finite(const double* values, std::size_t begin,
                                             std::size_t end) const {
    for (std::size_t cell = begin; cell < end; ++cell) {
        if (!std::isfinite(values[cell]) && material_ids_[cell] != 0) {
            return cell;
        }
    }
    return kNone;
}

// Conductivities of the cells of plane `x`. A cell outside the domain gets infinity, so that its
// half of a face adds no resistance; the contact resistance blocks the heat there.
void ConductionStep::plane_conductivity(std::size_t x, const double* temperature,
                                        double* result) const {
    const std::uint8_t* ids = material_ids_.data() + x * plane_cells_;
    const double* temperatures = temperature + x * plane_cells_;
    std::size_t segment = 0;
    for (std::size_t cell = 0; cell < plane_cells_; ++cell) {
        if (ids[cell] == 0) {
            result[cell] = kInfinity;
            continue;
        }
        const Material& material = materials_[ids[cell]];
        const std::vector<double>& nodes = material.conductivity_temperature;
        const double at = temperatures[cell];
        if (at <= nodes.front()) {
            result[cell] = material.conductivity.front();
        } else if (at >= nodes.back()) {
            result[cell] = material.conductivity.back();
        } else {
            segment = segment_of(nodes, at, segment);
            result[cell] = material.conductivity_slope[segment] * (at - nodes[segment]) +
                           material.conductivity[segment];
        }
    }
}

// The temperature at an enthalpy that the curve accepts: the root s of the quadratic of its
// segment, in the form that mrfoundry.solid.enthalpy derives. `segment` is a guess and gets the
// segment.
double ConductionStep::temperature_at(const Material& material, double enthalpy,
                                      std::size_t& segment) noexcept {
    const std::vector<double>& nodes = material.node_enthalpy;
    if (enthalpy >= nodes.back()) {
        return material.node_temperature.back();
    }
    const double at = std::max(enthalpy, nodes.front());
    segment = segment_of(nodes, at, segment);
    const double r = (at - nodes[segment]) / material.linear[segment];
    const double q = material.curvature[segment];
    // Both limits only remove rounding: the exact root is real and at most 1.
    const double root = std::sqrt(std::max(1.0 + 4.0 * q * r, 0.0));
    const double s = std::min(2.0 * r / (1.0 + root), 1.0);
    const double left = material.node_temperature[segment];
    const double right = material.node_temperature[segment + 1];
    return s == 1.0 ? right : left + (right - left) * s;
}

// Heat in W through the faces between `count` pairs of cells, from the upper into the lower one.
void ConductionStep::face_heat(const CellRow& lower, const CellRow& upper, std::size_t axis,
                               std::size_t count, double* contact, double* heat) const {
    for (std::size_t i = 0; i < count; ++i) {
        contact[i] = contact_resistance_[lower.material_id[i] * contact_size_ +
                                         upper.material_id[i]];
    }
    const double area = area_[axis];
    const double half = half_width_[axis];
    for (std::size_t i = 0; i < count; ++i) {
        const double resistance =
            half / lower.conductivity[i] + contact[i] + half / upper.conductivity[i];
        const double conductance = area / resistance;
        const double through = conductance * (upper.temperature[i] - lower.temperature[i]);
        // Towards a cell outside, `through` may be NaN: its temperature can be anything.
        heat[i] = conductance > 0.0 ? through : 0.0;
    }
}

// Computes the planes from `begin` to `end` - 1. Returns the first cell whose new enthalpy is
// outside the curve of its material, or kNone.
std::size_t ConductionStep::advance_planes(std::size_t begin, std::size_t end,
                                           const OldState& before, const NewState& after,
                                           double step_per_volume, Workspace& work,
                                           double* plane_heat) const {
    const std::size_t nx = shape_[0];
    const std::size_t ny = shape_[1];
    const std::size_t nz = shape_[2];
    const auto cells_at = [&](std::size_t x, std::size_t y, std::size_t z,
                              const std::vector<double>& conductivity) -> CellRow {
        const std::size_t cell = (x * ny + y) * nz + z;
        return {material_ids_.data() + cell, conductivity.data() + y * nz + z,
                before.temperature + cell};
    };
    std::size_t first_outside = kNone;
    std::size_t segment = 0;

    plane_conductivity(begin, before.temperature, work.conductivity_next.data());
    if (begin == 0) {
        std::fill(work.x_heat.begin(), work.x_heat.end(), 0.0);
    } else {
        plane_conductivity(begin - 1, before.temperature, work.conductivity_here.data());
        for (std::size_t y = 0; y < ny; ++y) {
            face_heat(cells_at(begin - 1, y, 0, work.conductivity_here),
                      cells_at(begin, y, 0, work.conductivity_next), 0, nz, work.contact.data(),
                      work.x_heat.data() + y * nz);
        }
    }

    for (std::size_t x = begin; x < end; ++x) {
        std::swap(work.conductivity_here, work.conductivity_next);
        if (x + 1 < nx) {
            plane_conductivity(x + 1, before.temperature, work.conductivity_next.data());
        }
        CompensatedSum outer_heat;
        std::size_t face = plane_first_face_[x];
        std::fill(work.y_heat_lower.begin(), work.y_heat_lower.end(), 0.0);

        for (std::size_t y = 0; y < ny; ++y) {
            const CellRow here = cells_at(x, y, 0, work.conductivity_here);
            const std::size_t first = (x * ny + y) * nz;
            double* rate = work.heat_rate.data();

            // x_heat holds the heat through the lower x faces and takes that of the upper ones.
            double* x_lower = work.x_heat.data() + y * nz;
            double* x_upper = work.x_heat_upper.data();
            if (x + 1 < nx) {
                face_heat(here, cells_at(x + 1, y, 0, work.conductivity_next), 0, nz,
                          work.contact.data(), x_upper);
            } else {
                std::fill_n(x_upper, nz, 0.0);
            }
            for (std::size_t z = 0; z < nz; ++z) {
                rate[z] = x_upper[z] - x_lower[z];
                x_lower[z] = x_upper[z];
            }

            const double* y_lower = work.y_heat_lower.data();
            double* y_upper = work.y_heat_upper.data();
            if (y + 1 < ny) {
                face_heat(here, cells_at(x, y + 1, 0, work.conductivity_here), 1, nz,
                          work.contact.data(), y_upper);
            } else {
                std::fill_n(y_upper, nz, 0.0);
            }
            for (std::size_t z = 0; z < nz; ++z) {
                rate[z] = rate[z] + y_upper[z] - y_lower[z];
            }
            std::swap(work.y_heat_lower, work.y_heat_upper);

            double* z_heat = work.z_heat.data();
            face_heat(here, cells_at(x, y, 1, work.conductivity_here), 2, nz - 1,
                      work.contact.data(), z_heat);
            z_heat[nz - 1] = 0.0;
            rate[0] += z_heat[0];
            for (std::size_t z = 1; z < nz; ++z) {
                rate[z] = rate[z] + z_heat[z] - z_heat[z - 1];
            }

            for (; face < plane_first_face_[x + 1] && outer_faces_[face].cell < first + nz;
                 ++face) {
                const FaceGroup& group = face_groups_[outer_faces_[face].group];
                const std::size_t z = outer_faces_[face].cell - first;
                const double conductance =
                    group.area / (group.width / (2.0 * here.conductivity[z]) + group.resistance);
                const double through = conductance * (group.temperature - here.temperature[z]);
                rate[z] += through;
                outer_heat.add(through);
            }

            for (std::size_t z = 0; z < nz; ++z) {
                after.enthalpy[first + z] =
                    before.enthalpy[first + z] + step_per_volume * rate[z];
            }
            for (std::size_t z = 0; z < nz; ++z) {
                const std::size_t cell = first + z;
                const std::uint8_t id = material_ids_[cell];
                if (id == 0) {
                    after.enthalpy[cell] = 0.0;
                    after.temperature[cell] = 0.0;
                    continue;
                }
                const Material& material = materials_[id];
                const double enthalpy = after.enthalpy[cell];
                if (!(enthalpy >= material.lowest_enthalpy &&
                      enthalpy <= material.highest_enthalpy)) {  // also NaN
                    first_outside = std::min(first_outside, cell);
                    after.temperature[cell] = 0.0;
                    continue;
                }
                after.temperature[cell] = temperature_at(material, enthalpy, segment);
            }
        }
        plane_heat[x] = outer_heat.value();
    }
    return first_outside;
}

double ConductionStep::advance(const OldState& before, const NewState& after, double time_step,
                               std::int64_t threads) const {
    const std::size_t most_workers = checked_threads(threads);
    const double step_per_volume = time_step / volume_;
    require(time_step > 0.0 && std::isfinite(time_step) && std::isfinite(step_per_volume),
            "time_step_s must be positive and finite, got " + number(time_step));

    const std::size_t nx = shape_[0];
    const std::size_t workers =
        std::min({most_workers, nx, std::max<std::size_t>(cells_ / kMinCellsPerThread, 1)});
    const std::size_t blocks = workers == 1 ? 1 : std::min(nx, workers * kBlocksPerThread);
    const auto first_plane = [&](std::size_t block) { return block * nx / blocks; };

    std::vector<std::size_t> first_bad(blocks, kNone);
    const auto refuse_first_bad = [&](const char* name, const double* values, const char* text) {
        const std::size_t cell = *std::min_element(first_bad.begin(), first_bad.end());
        if (cell != kNone) {
            refuse(std::string(name) + " is " + number(values[cell]) + " at " + where(cell) +
                   text + std::to_string(material_ids_[cell]));
        }
    };
    const auto require_finite = [&](const char* field, const double* old_values) {
        for_each_block(blocks, workers, [&](std::size_t, std::size_t block) {
            first_bad[block] = first_not_finite(old_values, first_plane(block) * plane_cells_,
                                                first_plane(block + 1) * plane_cells_);
        });
        refuse_first_bad(field, old_values, ", which has the material ID ");
    };
    require_finite("the old enthalpy_j_per_m3", before.enthalpy);
    require_finite("the old temperature_k", before.temperature);

    // Allocated here, before the first value is written.
    std::vector<double> plane_heat(nx);
    std::vector<Workspace> work;
    work.reserve(workers);
    for (std::size_t worker = 0; worker < workers; ++worker) {
        work.push_back(make_workspace());
    }
    for_each_block(blocks, workers, [&](std::size_t worker, std::size_t block) {
        first_bad[block] = advance_planes(first_plane(block), first_plane(block + 1), before, after,
                                          step_per_volume, work[worker], plane_heat.data());
    });
    refuse_first_bad("the new enthalpy_j_per_m3", after.enthalpy,
                     ", which is outside the enthalpy table of the material ID ");
    CompensatedSum outer_heat;
    for (const double heat : plane_heat) {
        outer_heat.add(heat);
    }
    return time_step * outer_heat.value();
}

}  // namespace mrfoundry::native
