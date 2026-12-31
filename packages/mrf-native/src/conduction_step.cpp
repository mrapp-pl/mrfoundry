// The conduction step of conduction_step.hpp.
//
// The step is the one of mrfoundry.solid.update_step.NumpyUpdateStep, and every value is computed
// by the same operations in the same order. IEEE 754 fixes the result of each of them, so the new
// enthalpies and temperatures have the same bits (mrfoundry.solid.native_step says where that
// ends). It needs arithmetic rounded to nearest and no fused multiply-add: that is off by
// CMakeLists.txt for GCC and Clang, and by the pragma below for MSVC.
//
// Order of the work. The grid is cut into blocks of planes of equal x. A thread goes through its
// block plane by plane and row by row, and keeps the resistances of the half cells of two planes
// and the heat through the x faces between them. All other work arrays are rows, which stay in the
// cache.
//
// Speed. Divisions take most of the time, and vector instructions do two of them in the time of
// one. They round like the scalar ones, so this changes no bit. The compilers use them for loops
// without a branch and without a table lookup. So the lookups come first: a row is cut into runs of
// cells with the same material and in the same piece of a curve, and the cells of a run share all
// coefficients. The grids of castings have long runs: most cells are sand, and sand changes slowly.
// In a grid without any runs the step is slower than one that looks up every cell.
//
// Balance. The heat through a face is a function of the cell on its lower side and the one on
// its upper side, in this order (heat_through). It is added to the lower cell and subtracted from
// the upper one. Within a block it is computed once. The faces between two blocks are computed
// twice, once by each block, from the same arrays by the same function with the same order of
// the two cells, so both get the same bits, and what one block adds the other subtracts.
//
// Parts. A step can compute the cells of a box alone, or those around it. The rows of a plane are then
// cut into the spans of cells that belong to the part, and the operations on them stay the same. The
// heat through a side of the box is computed with the box and kept for the cells beyond it; the step
// of the cells around has no heat of its own through these faces.
//
// Threads. A block writes only its own cells, and what it writes depends on `before` alone. The
// heat through the outer faces is summed per plane, and the planes are summed in their order. So
// nothing depends on the cut into blocks or on the threads.

#include "conduction_step.hpp"

#include <algorithm>
#include <bit>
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
// every block computes the half cells of two planes that its neighbors compute as well.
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

// Whether `count` values are all finite. A value is not if its exponent has only ones, and then
// adding one to the exponent carries into the sign bit, which was cleared.
bool all_finite(const double* values, std::size_t count) noexcept {
    constexpr std::uint64_t kExponent = 0x7FF0'0000'0000'0000;
    constexpr std::uint64_t kOne = 0x0010'0000'0000'0000;
    std::uint64_t carries = 0;
    for (std::size_t i = 0; i < count; ++i) {
        carries |= (std::bit_cast<std::uint64_t>(values[i]) & kExponent) + kOne;
    }
    return (carries >> 63) == 0;
}

// The piece that holds `at`, which must not lie before the first one.
template <typename Piece>
const Piece& piece_at(const std::vector<Piece>& pieces, double at) noexcept {
    const auto after =
        std::upper_bound(pieces.begin() + 1, pieces.end(), at,
                         [](double value, const Piece& piece) { return value < piece.low; });
    return *(after - 1);
}

// Whether `count` values all lie in `piece`. The loop has no early end, so that it is vectorized.
template <typename Piece>
bool all_in(const Piece& piece, const double* values, std::size_t count) noexcept {
    const double low = piece.low;
    const double high = piece.high;
    std::uint64_t outside = 0;
    for (std::size_t i = 0; i < count; ++i) {
        outside |= values[i] >= low && values[i] < high ? 0U : 1U;
    }
    return outside == 0;
}

// The end of the run of values in `piece` that starts at `begin`.
template <typename Piece>
std::size_t run_end(const Piece& piece, const double* values, std::size_t begin,
                    std::size_t end) noexcept {
    constexpr std::size_t kAtOnce = 32;
    std::size_t i = begin + 1;
    while (i < end) {
        const std::size_t count = std::min(kAtOnce, end - i);
        if (!all_in(piece, values + i, count)) {
            break;
        }
        i += count;
    }
    while (i < end && all_in(piece, values + i, 1)) {
        ++i;
    }
    return i;
}

// Heat in W through `count` faces with one contact resistance, from the upper cells into the lower
// ones.
void heat_through(std::size_t count, double area, double contact,
                  const double* __restrict lower_half, const double* __restrict upper_half,
                  const double* __restrict lower_temperature,
                  const double* __restrict upper_temperature, double* __restrict heat) noexcept {
    for (std::size_t i = 0; i < count; ++i) {
        const double conductance = area / (lower_half[i] + contact + upper_half[i]);
        const double through = conductance * (upper_temperature[i] - lower_temperature[i]);
        // Towards a cell outside, `through` may be NaN: its temperature can be anything.
        heat[i] = conductance > 0.0 ? through : 0.0;
    }
}

// The heat rate into `count` cells of a row from the heat through their faces: x_lower to z_heat are
// those of the first cell, and z_heat[i] is the heat through the lower face of cell i. Then the upper
// x face becomes the lower one of the next plane.
void heat_rates(std::size_t count, double* __restrict x_lower, const double* __restrict x_upper,
                const double* __restrict y_lower, const double* __restrict y_upper,
                const double* __restrict z_heat, double* __restrict rate) noexcept {
    for (std::size_t i = 0; i < count; ++i) {
        rate[i] = x_upper[i] - x_lower[i] + y_upper[i] - y_lower[i] + z_heat[i + 1] - z_heat[i];
        x_lower[i] = x_upper[i];
    }
}

// The new enthalpies of `count` cells.
void new_enthalpies(std::size_t count, double step_per_volume, const double* __restrict old,
                    const double* __restrict rate, double* __restrict result) noexcept {
    for (std::size_t i = 0; i < count; ++i) {
        result[i] = old[i] + step_per_volume * rate[i];
    }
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
                               const std::vector<OuterFaceGroup>& outer_faces,
                               const std::array<OwnContacts, 3>& own_contacts,
                               const CellContents& contents)
    : shape_(grid_shape),
      plane_cells_(grid_shape[1] * grid_shape[2]),
      cells_(grid_shape[0] * plane_cells_),
      volume_(spacing[0] * spacing[1] * spacing[2]),
      contact_resistance_(std::move(contact_resistance)),
      contact_size_(contact_size) {
    require(cells_ > 0, "material_ids must hold at least one cell");
    for (std::size_t axis = 0; axis < 3; ++axis) {
        area_[axis] = volume_ / spacing[axis];
        require(std::isfinite(spacing[axis]) && spacing[axis] > 0.0 &&
                    std::isnormal(volume_) && std::isnormal(area_[axis]),
                "spacing_m must be three positive lengths whose product is a normal number");
        const double half = spacing[axis] / 2.0;
        const auto same = std::find(half_widths_.begin(), half_widths_.end(), half);
        width_of_[axis] = static_cast<std::size_t>(same - half_widths_.begin());
        if (same == half_widths_.end()) {
            half_widths_.push_back(half);
        }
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
    add_rows(material_ids);
    add_outer_faces(outer_faces);
    for (std::size_t axis = 0; axis < 3; ++axis) {
        add_own_contacts(axis, own_contacts[axis]);
    }
    add_contents(contents);
}

void ConductionStep::add_rows(const std::uint8_t* material_ids) {
    const std::size_t nz = shape_[2];
    row_first_run_.push_back(0);
    for (std::size_t first = 0; first < cells_; first += nz) {
        const std::uint8_t* ids = material_ids + first;
        for (std::size_t z = 0; z < nz; ++z) {
            if (z > 0 && ids[z] == ids[z - 1]) {
                runs_.back().end = z + 1;
                continue;
            }
            if (ids[z] >= contact_size_ ||
                (ids[z] != 0 && materials_[ids[z]].temperature.empty())) {
                refuse("material_ids has the ID " + std::to_string(ids[z]) + " at " +
                       where(first + z) + ", which has no curves or no contact resistance");
            }
            runs_.push_back({z + 1, ids[z]});
        }
        row_first_run_.push_back(runs_.size());
    }
    runs_.shrink_to_fit();
}

void ConductionStep::add_material(const MaterialCurves& curves) {
    const std::string name = "material ID " + std::to_string(curves.material_id);
    require(curves.material_id >= 1 && curves.material_id <= 255,
            name + " is outside 1 to 255");
    Material& material = materials_[static_cast<std::size_t>(curves.material_id)];
    require(material.temperature.empty(), name + " is given twice");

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
    const std::vector<double>& enthalpy = curves.node_enthalpy;
    const std::vector<double>& temperature = curves.node_temperature;
    // An enthalpy outside the curve by rounding gets the temperature of the end: 0 * s is zero.
    const auto constant = [&](double low, double high, double at) {
        material.temperature.push_back({low, high, low, 1.0, 0.0, at, at});
    };
    // Where nodes are equal, the last segment that starts there counts, as in the lookup.
    const auto after = std::upper_bound(enthalpy.begin(), enthalpy.end(), enthalpy.front());
    const auto first = std::min(static_cast<std::size_t>(after - enthalpy.begin()), nodes - 1) - 1;
    constant(enthalpy.front() - curves.enthalpy_rounding, enthalpy.front(), temperature[first]);
    for (std::size_t i = 0; i + 1 < nodes; ++i) {
        const double curvature = curves.quadratic[i] / curves.linear[i];
        require(std::isfinite(curves.linear[i]) && curves.linear[i] > 0.0 &&
                    std::isfinite(curvature),
                name + ": every segment of the enthalpy curve must rise");
        material.temperature.push_back({enthalpy[i], enthalpy[i + 1], enthalpy[i],
                                        curves.linear[i], curvature, temperature[i],
                                        temperature[i + 1]});
    }
    // `high` is not part of a piece, but the end with the rounding is still accepted.
    constant(enthalpy.back(),
             std::nextafter(enthalpy.back() + curves.enthalpy_rounding, kInfinity),
             temperature.back());

    const std::size_t points = curves.conductivity_temperature.size();
    require(points >= 1 && curves.conductivity.size() == points,
            name + ": the conductivity needs one or more points");
    require(all_finite(curves.conductivity_temperature) && all_finite(curves.conductivity) &&
                std::all_of(curves.conductivity.begin(), curves.conductivity.end(),
                            [](double value) { return value > 0.0; }),
            name + ": the conductivity must be positive and finite");
    const std::vector<double>& at = curves.conductivity_temperature;
    const std::vector<double>& value = curves.conductivity;
    material.conductivity.push_back({-kInfinity, at.front(), at.front(), 0.0, value.front()});
    for (std::size_t i = 0; i + 1 < points; ++i) {
        const double width = at[i + 1] - at[i];
        const double slope = (value[i + 1] - value[i]) / width;
        require(width > 0.0 && std::isfinite(slope),
                name + ": the temperatures of the conductivity must increase");
        material.conductivity.push_back({at[i], at[i + 1], at[i], slope, value[i]});
    }
    material.conductivity.push_back({at.back(), kInfinity, at.back(), 0.0, value.back()});
}

void ConductionStep::add_outer_faces(const std::vector<OuterFaceGroup>& groups) {
    std::size_t count = 0;
    for (const OuterFaceGroup& group : groups) {
        require(group.axis >= 0 && group.axis <= 2, "the axis of outer faces must be 0, 1 or 2");
        require(std::isfinite(group.temperature), "the temperature of outer faces must be finite");
        require(group.resistance >= 0.0, "the resistance of outer faces must not be negative");
        const auto axis = static_cast<std::size_t>(group.axis);
        face_groups_.push_back({axis, group.temperature, group.resistance});
        count += group.cells.size();
    }
    outer_faces_.reserve(count);
    for (std::size_t group = 0; group < groups.size(); ++group) {
        for (const std::int64_t index : groups[group].cells) {
            // A negative index becomes a very large one.
            const auto cell = static_cast<std::size_t>(index);
            require(index >= 0 && cell < cells_ && material_id_at(cell) != 0,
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

void ConductionStep::add_own_contacts(std::size_t axis, const OwnContacts& contacts) {
    const std::size_t count = contacts.cells.size();
    require(contacts.resistance.size() == count,
            "every face with a contact resistance of its own needs one cell and one resistance");
    if (count == 0) {
        return;
    }
    const std::size_t nz = shape_[2];
    const std::array<std::size_t, 3> stride{plane_cells_, nz, 1};
    std::vector<OwnContact>& faces = own_contacts_[axis];
    std::vector<std::size_t>& row_first = row_first_contact_[axis];
    faces.reserve(count);
    row_first.reserve(cells_ / nz + 1);
    for (std::size_t i = 0; i < count; ++i) {
        // A negative index becomes a very large one.
        const auto cell = static_cast<std::size_t>(contacts.cells[i]);
        require(cell < cells_ && (i == 0 || contacts.cells[i] > contacts.cells[i - 1]),
                "the cells of the contact resistances must be ascending and in the grid");
        require(cell / stride[axis] % shape_[axis] + 1 < shape_[axis] &&
                    material_id_at(cell) != 0 && material_id_at(cell + stride[axis]) != 0,
                "a face with a contact resistance of its own must lie between two cells of the "
                "domain");
        require(contacts.resistance[i] >= 0.0 && std::isfinite(contacts.resistance[i]),
                "a contact resistance of a face must be finite and not negative");
        while (row_first.size() <= cell / nz) {
            row_first.push_back(i);
        }
        faces.push_back({cell % nz, contacts.resistance[i]});
    }
    row_first.resize(cells_ / nz + 1, count);
}

void ConductionStep::add_contents(const CellContents& contents) {
    const std::size_t count = contents.cells.size();
    require(contents.contents.size() == count, "every cell with a content needs one content");
    if (count == 0) {
        return;
    }
    const std::size_t nz = shape_[2];
    own_contents_.reserve(count);
    row_first_content_.reserve(cells_ / nz + 1);
    for (std::size_t i = 0; i < count; ++i) {
        // A negative index becomes a very large one.
        const auto cell = static_cast<std::size_t>(contents.cells[i]);
        require(cell < cells_ && (i == 0 || contents.cells[i] > contents.cells[i - 1]) &&
                    material_id_at(cell) != 0,
                "the cells of the contents must be ascending and in the domain");
        require(contents.contents[i] > 0.0 && std::isfinite(contents.contents[i]),
                "the content of a cell must be above 0 and finite");
        while (row_first_content_.size() <= cell / nz) {
            row_first_content_.push_back(i);
        }
        own_contents_.push_back({cell % nz, contents.contents[i]});
    }
    row_first_content_.resize(cells_ / nz + 1, count);
}

ConductionStep::Workspace ConductionStep::make_workspace() const {
    const std::vector<double> half_cells(half_widths_.size() * plane_cells_);
    const std::vector<double> plane(plane_cells_);
    const std::vector<double> row(shape_[2]);
    const std::vector<double> row_faces(shape_[2] + 1);
    return {half_cells, half_cells, plane, row, row, row, row_faces, row};
}

std::string ConductionStep::where(std::size_t cell) const {
    const std::size_t in_plane = cell % plane_cells_;
    return "cell (" + std::to_string(cell / plane_cells_) + ", " +
           std::to_string(in_plane / shape_[2]) + ", " + std::to_string(in_plane % shape_[2]) + ")";
}

// The material ID of a cell. It looks through the runs of its row.
std::uint8_t ConductionStep::material_id_at(std::size_t cell) const {
    const Run* run = runs_.data() + row_first_run_[cell / shape_[2]];
    while (run->end <= cell % shape_[2]) {
        ++run;
    }
    return run->material_id;
}

ConductionStep::Spans ConductionStep::spans(const Part& part, bool crossed) const noexcept {
    const std::size_t nz = shape_[2];
    if (part.cells == Cells::box) {
        return {{{part.box.begin[2], part.box.end[2]}, {nz, nz}}};
    }
    if (part.cells == Cells::around && crossed) {
        return {{{0, part.box.begin[2]}, {part.box.end[2], nz}}};
    }
    return {{{0, nz}, {nz, nz}}};
}

// The first cell of `part` in the domain and the planes from `begin_plane` to `end_plane` - 1 whose
// value is not finite, or kNone.
std::size_t ConductionStep::first_not_finite(const double* values, std::size_t begin_plane,
                                             std::size_t end_plane, const Part& part) const {
    for (std::size_t row = begin_plane * shape_[1]; row < end_plane * shape_[1]; ++row) {
        const bool crossed = part.crosses(row / shape_[1], row % shape_[1]);
        if (part.cells == Cells::box && !crossed) {
            continue;
        }
        const double* row_values = values + row * shape_[2];
        for (const Span& cells : spans(part, crossed)) {
            std::size_t z = cells.begin;
            for (const Run* run = runs_.data() + row_first_run_[row]; z < cells.end; ++run) {
                const std::size_t end = std::min(run->end, cells.end);
                if (end <= z) {
                    continue;
                }
                if (run->material_id == 0 || all_finite(row_values + z, end - z)) {
                    z = end;
                    continue;
                }
                for (; z < end; ++z) {
                    if (!std::isfinite(row_values[z])) {
                        return row * shape_[2] + z;
                    }
                }
            }
        }
    }
    return kNone;
}

// The resistance of half of each cell of plane `x` to heat through 1 m2, across each of
// half_widths_: one plane of values after the other. It is zero for a cell outside the domain,
// where the contact resistance blocks the heat. Computed are the cells of `part`, and for a box the
// layer around it as well.
void ConductionStep::half_resistances(std::size_t x, const double* temperature, const Part& part,
                                      double* result) const {
    const std::size_t ny = shape_[1];
    const std::size_t nz = shape_[2];
    const bool only_box = part.cells == Cells::box;
    const std::size_t begin_y = only_box ? std::max<std::size_t>(part.box.begin[1], 1) - 1 : 0;
    const std::size_t end_y = only_box ? std::min(part.box.end[1] + 1, ny) : ny;
    for (std::size_t width = 0; width < half_widths_.size(); ++width) {
        const double half = half_widths_[width];
        for (std::size_t y = begin_y; y < end_y; ++y) {
            const std::size_t row = x * ny + y;
            const double* __restrict at = temperature + row * nz;
            double* __restrict resistance = result + (width * ny + y) * nz;
            Spans row_cells = spans(part, part.crosses(x, y));
            if (only_box) {
                row_cells[0] = {std::max<std::size_t>(part.box.begin[2], 1) - 1,
                                std::min(part.box.end[2] + 1, nz)};
            }
            for (const Span& cells : row_cells) {
                std::size_t z = cells.begin;
                for (const Run* run = runs_.data() + row_first_run_[row]; z < cells.end; ++run) {
                    const std::size_t run_stop = std::min(run->end, cells.end);
                    if (run_stop <= z) {
                        continue;
                    }
                    if (run->material_id == 0) {
                        std::fill(resistance + z, resistance + run_stop, 0.0);
                        z = run_stop;
                        continue;
                    }
                    const std::vector<ConductivityPiece>& pieces =
                        materials_[run->material_id].conductivity;
                    while (z < run_stop) {
                        const ConductivityPiece piece = piece_at(pieces, at[z]);
                        const std::size_t end = run_end(piece, at, z, run_stop);
                        for (; z < end; ++z) {
                            resistance[z] =
                                half / (piece.slope * (at[z] - piece.node) + piece.value);
                        }
                    }
                }
            }
        }
    }
}

// Heat in W through the faces between the `cells` of two rows, from the upper row into the lower one.
void ConductionStep::heat_between_rows(const CellRow& lower, const CellRow& upper,
                                       std::size_t axis, const Span& cells, double* heat) const {
    const Run* lower_run = lower.runs;
    const Run* upper_run = upper.runs;
    for (std::size_t z = cells.begin; z < cells.end;) {
        while (lower_run->end <= z) {
            ++lower_run;
        }
        while (upper_run->end <= z) {
            ++upper_run;
        }
        const std::size_t end = std::min({lower_run->end, upper_run->end, cells.end});
        heat_through(end - z, area_[axis], contact(*lower_run, *upper_run),
                     lower.half_resistance + z, upper.half_resistance + z, lower.temperature + z,
                     upper.temperature + z, heat + z);
        z = end;
    }
}

// Computes the heat again for those of the `faces` between the cells of `row`, which are `lower`,
// and `upper` that have a contact resistance of their own.
void ConductionStep::heat_through_own_contacts(std::size_t row, std::size_t axis,
                                               const CellRow& lower, const CellRow& upper,
                                               const Span& faces, double* heat) const {
    const std::vector<std::size_t>& row_first = row_first_contact_[axis];
    if (row_first.empty()) {
        return;
    }
    for (std::size_t i = row_first[row]; i < row_first[row + 1]; ++i) {
        const OwnContact& face = own_contacts_[axis][i];
        if (face.z < faces.begin || face.z >= faces.end) {
            continue;
        }
        heat_through(1, area_[axis], face.resistance, lower.half_resistance + face.z,
                     upper.half_resistance + face.z, lower.temperature + face.z,
                     upper.temperature + face.z, heat + face.z);
    }
}

// Heat in W through the faces between the `cells` of a row: heat[z] from cell z + 1 into cell z.
void ConductionStep::heat_within_row(const CellRow& row, const Span& cells, double* heat) const {
    const auto through = [&](std::size_t begin, std::size_t end, double resistance) {
        heat_through(end - begin, area_[2], resistance, row.half_resistance + begin,
                     row.half_resistance + begin + 1, row.temperature + begin,
                     row.temperature + begin + 1, heat + begin);
    };
    const Run* run = row.runs;
    for (std::size_t z = cells.begin; z < cells.end; ++run) {
        if (run->end <= z) {
            continue;
        }
        const std::size_t end = std::min(run->end, cells.end);
        through(z, end - 1, contact(*run, *run));
        if (end < cells.end) {
            through(end - 1, end, contact(run[0], run[1]));
        }
        z = end;
    }
}

// The temperatures of the `cells` of `row`, whose enthalpies and temperatures the pointers give.
// Outside the domain it sets both to zero. Returns the first cell whose enthalpy is outside the
// curve of its material, or kNone.
//
// The temperature is the root s of the quadratic of its segment, in the form that
// mrfoundry.solid.enthalpy derives.
std::size_t ConductionStep::row_temperatures(std::size_t row, const Span& cells,
                                             double* __restrict enthalpy,
                                             double* __restrict temperature) const {
    std::size_t first_outside = kNone;
    std::size_t z = cells.begin;
    for (const Run* run = runs_.data() + row_first_run_[row]; z < cells.end; ++run) {
        const std::size_t run_stop = std::min(run->end, cells.end);
        if (run_stop <= z) {
            continue;
        }
        if (run->material_id == 0) {
            std::fill(enthalpy + z, enthalpy + run_stop, 0.0);
            std::fill(temperature + z, temperature + run_stop, 0.0);
            z = run_stop;
            continue;
        }
        const std::vector<EnthalpyPiece>& pieces = materials_[run->material_id].temperature;
        while (z < run_stop) {
            if (!(enthalpy[z] >= pieces.front().low && enthalpy[z] < pieces.back().high)) {
                first_outside = std::min(first_outside, row * shape_[2] + z);  // also NaN
                temperature[z] = 0.0;
                ++z;
                continue;
            }
            const EnthalpyPiece piece = piece_at(pieces, enthalpy[z]);
            const std::size_t end = run_end(piece, enthalpy, z, run_stop);
            for (; z < end; ++z) {
                const double r = (enthalpy[z] - piece.node) / piece.linear;
                // Both limits only remove rounding: the exact root is real and at most 1. They are
                // written with ?: because std::max keeps GCC from vectorizing the loop.
                const double square = 1.0 + 4.0 * piece.curvature * r;
                const double root = std::sqrt(square < 0.0 ? 0.0 : square);
                const double share = 2.0 * r / (1.0 + root);
                const double s = 1.0 < share ? 1.0 : share;
                const double between = piece.left + (piece.right - piece.left) * s;
                temperature[z] = s == 1.0 ? piece.right : between;
            }
        }
    }
    return first_outside;
}

// Computes the cells of `part` in the planes from `begin` to `end` - 1. Returns the first cell whose
// new enthalpy is outside the curve of its material, or kNone.
std::size_t ConductionStep::advance_planes(std::size_t begin, std::size_t end,
                                           const OldState& before, const NewState& after,
                                           double time_step, const Part& part, Workspace& work,
                                           double* plane_heat) const {
    const std::size_t nx = shape_[0];
    const std::size_t ny = shape_[1];
    const std::size_t nz = shape_[2];
    const double step_per_volume = time_step / volume_;
    const CellBox& box = part.box;
    const bool only_box = part.cells == Cells::box;
    const bool only_around = part.cells == Cells::around;
    const std::size_t begin_y = only_box ? box.begin[1] : 0;
    const std::size_t end_y = only_box ? box.end[1] : ny;
    // The row at (x, y), for the faces normal to `axis`.
    const auto cells_at = [&](std::size_t x, std::size_t y, std::size_t axis,
                              const std::vector<double>& half) -> CellRow {
        const std::size_t row = x * ny + y;
        return {runs_.data() + row_first_run_[row],
                half.data() + width_of_[axis] * plane_cells_ + y * nz,
                before.temperature + row * nz};
    };
    // The heat between the row `row` and the one above it along `axis`. `crossed` tells whether the
    // box has cells of either: for the cells around, no heat passes these faces here.
    const auto between = [&](std::size_t row, std::size_t axis, const CellRow& lower,
                             const CellRow& upper, bool crossed, double* heat) {
        for (const Span& faces : spans(part, crossed)) {
            heat_between_rows(lower, upper, axis, faces, heat);
            heat_through_own_contacts(row, axis, lower, upper, faces, heat);
        }
        if (only_around && crossed) {
            std::fill(heat + box.begin[2], heat + box.end[2], 0.0);
        }
    };
    // The place of the first face of a row in the heat through a side of the box along x or y.
    const std::size_t box_nz = box.end[2] - box.begin[2];
    const auto side_row = [&](std::size_t side, std::size_t index) -> double* {
        return part.heat[side] + index * box_nz;
    };
    const auto keep_heat = [&](double* side, const double* heat, double sign_step) {
        for (std::size_t i = 0; i < box_nz; ++i) {
            side[i] += sign_step * heat[box.begin[2] + i];
        }
    };
    std::size_t first_outside = kNone;

    if (begin == 0) {
        std::fill(work.x_heat.begin(), work.x_heat.end(), 0.0);
        half_resistances(begin, before.temperature, part, work.half_next.data());
    } else {
        half_resistances(begin - 1, before.temperature, part, work.half_next.data());
        std::swap(work.half_here, work.half_next);
        half_resistances(begin, before.temperature, part, work.half_next.data());
        for (std::size_t y = begin_y; y < end_y; ++y) {
            between((begin - 1) * ny + y, 0, cells_at(begin - 1, y, 0, work.half_here),
                    cells_at(begin, y, 0, work.half_next),
                    part.crosses(begin - 1, y) || part.crosses(begin, y),
                    work.x_heat.data() + y * nz);
        }
    }

    for (std::size_t x = begin; x < end; ++x) {
        std::swap(work.half_here, work.half_next);
        if (x + 1 < nx) {
            half_resistances(x + 1, before.temperature, part, work.half_next.data());
        }
        CompensatedSum outer_heat;
        std::size_t face = plane_first_face_[x];
        if (begin_y == 0) {
            std::fill(work.y_heat_lower.begin(), work.y_heat_lower.end(), 0.0);
        } else {
            between(x * ny + begin_y - 1, 1, cells_at(x, begin_y - 1, 1, work.half_here),
                    cells_at(x, begin_y, 1, work.half_here), true, work.y_heat_lower.data());
        }

        for (std::size_t y = begin_y; y < end_y; ++y) {
            const std::size_t row = x * ny + y;
            const std::size_t first = row * nz;
            const bool crossed = part.crosses(x, y);
            const Spans row_cells = spans(part, crossed);

            // The heat through the upper faces of the row. That through the lower ones is there:
            // x_heat has it from the plane before, y_heat_lower from the row before.
            double* __restrict x_lower = work.x_heat.data() + y * nz;
            double* __restrict x_upper = work.x_heat_upper.data();
            if (x + 1 < nx) {
                between(row, 0, cells_at(x, y, 0, work.half_here),
                        cells_at(x + 1, y, 0, work.half_next), crossed || part.crosses(x + 1, y),
                        x_upper);
            } else {
                std::fill_n(x_upper, nz, 0.0);
            }
            const double* __restrict y_lower = work.y_heat_lower.data();
            double* __restrict y_upper = work.y_heat_upper.data();
            if (y + 1 < ny) {
                between(row, 1, cells_at(x, y, 1, work.half_here),
                        cells_at(x, y + 1, 1, work.half_here), crossed || part.crosses(x, y + 1),
                        y_upper);
            } else {
                std::fill_n(y_upper, nz, 0.0);
            }
            // z_heat[z] is the heat through the lower face of cell z. Its two ends stay zero.
            double* __restrict z_heat = work.z_heat.data();
            const CellRow along_z = cells_at(x, y, 2, work.half_here);
            const CellRow one_up{along_z.runs, along_z.half_resistance + 1,
                                 along_z.temperature + 1};
            for (Span cells : row_cells) {
                if (cells.begin == cells.end) {
                    continue;
                }
                if (only_box) {  // with the cells beyond the sides
                    cells = {std::max<std::size_t>(cells.begin, 1) - 1, std::min(cells.end + 1, nz)};
                }
                heat_within_row(along_z, cells, z_heat + 1);
                heat_through_own_contacts(row, 2, along_z, one_up, {cells.begin, cells.end - 1},
                                          z_heat + 1);
            }
            if (only_around && crossed) {
                z_heat[box.begin[2]] = 0.0;
                z_heat[box.end[2]] = 0.0;
            }

            if (only_box) {
                const std::size_t in_x = x - box.begin[0];
                const std::size_t in_y = y - box.begin[1];
                if (x == box.begin[0] && part.heat[0] != nullptr) {
                    keep_heat(side_row(0, in_y), x_lower, time_step);
                }
                if (x + 1 == box.end[0] && part.heat[1] != nullptr) {
                    keep_heat(side_row(1, in_y), x_upper, -time_step);
                }
                if (y == box.begin[1] && part.heat[2] != nullptr) {
                    keep_heat(side_row(2, in_x), y_lower, time_step);
                }
                if (y + 1 == box.end[1] && part.heat[3] != nullptr) {
                    keep_heat(side_row(3, in_x), y_upper, -time_step);
                }
                const std::size_t in_plane = in_x * (box.end[1] - box.begin[1]) + in_y;
                if (part.heat[4] != nullptr) {
                    part.heat[4][in_plane] += time_step * z_heat[box.begin[2]];
                }
                if (part.heat[5] != nullptr) {
                    part.heat[5][in_plane] -= time_step * z_heat[box.end[2]];
                }
            }

            double* __restrict rate = work.heat_rate.data();
            for (const Span& cells : row_cells) {
                const std::size_t z = cells.begin;
                heat_rates(cells.end - z, x_lower + z, x_upper + z, y_lower + z, y_upper + z,
                           z_heat + z, rate + z);
            }
            if (only_around && crossed) {
                std::fill(x_lower + box.begin[2], x_lower + box.end[2], 0.0);
            }
            std::swap(work.y_heat_lower, work.y_heat_upper);

            for (; face < plane_first_face_[x + 1] && outer_faces_[face].cell < first + nz;
                 ++face) {
                if (outer_faces_[face].cell < first) {
                    continue;  // a row below the box
                }
                const FaceGroup& group = face_groups_[outer_faces_[face].group];
                const std::size_t z = outer_faces_[face].cell - first;
                const bool in_box = crossed && z >= box.begin[2] && z < box.end[2];
                if ((only_box && !in_box) || (only_around && in_box)) {
                    continue;
                }
                const CellRow cells = cells_at(x, y, group.axis, work.half_here);
                // half / k has the bits of width / (2 * k), as NumpyUpdateStep computes it.
                const double conductance =
                    area_[group.axis] / (cells.half_resistance[z] + group.resistance);
                const double through = conductance * (group.temperature - cells.temperature[z]);
                rate[z] += through;
                outer_heat.add(through);
            }

            // The rate per full cell: a cell with half the metal changes twice as fast.
            if (!row_first_content_.empty()) {
                for (std::size_t i = row_first_content_[row]; i < row_first_content_[row + 1];
                     ++i) {
                    rate[own_contents_[i].z] /= own_contents_[i].content;
                }
            }

            const double* __restrict old_enthalpy = before.enthalpy + first;
            double* __restrict new_enthalpy = after.enthalpy + first;
            for (const Span& cells : row_cells) {
                const std::size_t z = cells.begin;
                new_enthalpies(cells.end - z, step_per_volume, old_enthalpy + z, rate + z,
                               new_enthalpy + z);
            }
            if (only_around) {
                add_box_heat(part, x, y, new_enthalpy);
            }
            for (const Span& cells : row_cells) {
                first_outside =
                    std::min(first_outside, row_temperatures(row, cells, new_enthalpy,
                                                             after.temperature + first));
            }
        }
        plane_heat[x] = outer_heat.value();
    }
    return first_outside;
}

// The content of cell z of a row, in cell volumes.
double ConductionStep::content_at(std::size_t row, std::size_t z) const {
    if (row_first_content_.empty()) {
        return 1.0;
    }
    const auto begin = own_contents_.begin();
    const auto end = begin + static_cast<std::ptrdiff_t>(row_first_content_[row + 1]);
    const auto found =
        std::lower_bound(begin + static_cast<std::ptrdiff_t>(row_first_content_[row]), end, z,
                         [](const OwnContent& own, std::size_t at) { return own.z < at; });
    return found != end && found->z == z ? found->content : 1.0;
}

// Adds the heat that left the box to the cells of the row at (x, y) beyond its sides.
void ConductionStep::add_box_heat(const Part& part, std::size_t x, std::size_t y,
                                  double* enthalpy) const {
    const CellBox& box = part.box;
    const std::size_t box_nz = box.end[2] - box.begin[2];
    const bool in_x = x >= box.begin[0] && x < box.end[0];
    const bool in_y = y >= box.begin[1] && y < box.end[1];
    const std::size_t row = x * shape_[1] + y;
    const auto add = [&](std::size_t side, std::size_t index) {
        const double* heat = part.heat[side] + index * box_nz;
        for (std::size_t i = 0; i < box_nz; ++i) {
            const std::size_t z = box.begin[2] + i;
            enthalpy[z] += heat[i] / volume_ / content_at(row, z);
        }
    };
    if (in_y && x + 1 == box.begin[0]) {
        add(0, y - box.begin[1]);
    } else if (in_y && x == box.end[0]) {
        add(1, y - box.begin[1]);
    } else if (in_x && y + 1 == box.begin[1]) {
        add(2, x - box.begin[0]);
    } else if (in_x && y == box.end[1]) {
        add(3, x - box.begin[0]);
    } else if (in_x && in_y) {
        const std::size_t in_plane =
            (x - box.begin[0]) * (box.end[1] - box.begin[1]) + y - box.begin[1];
        if (box.begin[2] > 0) {
            const std::size_t z = box.begin[2] - 1;
            enthalpy[z] += part.heat[4][in_plane] / volume_ / content_at(row, z);
        }
        if (box.end[2] < shape_[2]) {
            const std::size_t z = box.end[2];
            enthalpy[z] += part.heat[5][in_plane] / volume_ / content_at(row, z);
        }
    }
}

void ConductionStep::check_box(const CellBox& box, const BoxHeat& heat) const {
    for (std::size_t axis = 0; axis < 3; ++axis) {
        require(box.begin[axis] < box.end[axis] && box.end[axis] <= shape_[axis],
                "the box must have cells and lie in the grid");
    }
    for (std::size_t axis = 0; axis < 3; ++axis) {
        require((heat[2 * axis] != nullptr) == (box.begin[axis] > 0) &&
                    (heat[2 * axis + 1] != nullptr) == (box.end[axis] < shape_[axis]),
                "box_heat_j must have an array for each side of the box with cells beyond it, and "
                "None for the others");
    }
}

double ConductionStep::advance(const OldState& before, const NewState& after, double time_step,
                               std::int64_t threads) const {
    return advance_part(before, after, time_step, {}, threads);
}

double ConductionStep::advance_box(const OldState& before, const NewState& after,
                                   double time_step, const CellBox& box, const BoxHeat& heat,
                                   std::int64_t threads) const {
    check_box(box, heat);
    return advance_part(before, after, time_step, {Cells::box, box, heat}, threads);
}

double ConductionStep::advance_around(const OldState& before, const NewState& after,
                                      double time_step, const CellBox& box, const BoxHeat& heat,
                                      std::int64_t threads) const {
    check_box(box, heat);
    return advance_part(before, after, time_step, {Cells::around, box, heat}, threads);
}

double ConductionStep::advance_part(const OldState& before, const NewState& after,
                                    double time_step, const Part& part,
                                    std::int64_t threads) const {
    const std::size_t most_workers = checked_threads(threads);
    const double step_per_volume = time_step / volume_;
    require(time_step > 0.0 && std::isfinite(time_step) && std::isfinite(step_per_volume),
            "time_step_s must be positive and finite, got " + number(time_step));

    const CellBox& box = part.box;
    const bool only_box = part.cells == Cells::box;
    const std::size_t begin_x = only_box ? box.begin[0] : 0;
    const std::size_t planes = only_box ? box.end[0] - box.begin[0] : shape_[0];
    const std::size_t in_box = (box.end[0] - box.begin[0]) * (box.end[1] - box.begin[1]) *
                               (box.end[2] - box.begin[2]);  // zero without a box
    const std::size_t cells = only_box ? in_box : cells_ - in_box;
    const std::size_t workers =
        std::min({most_workers, planes, std::max<std::size_t>(cells / kMinCellsPerThread, 1)});
    const std::size_t blocks = workers == 1 ? 1 : std::min(planes, workers * kBlocksPerThread);
    const auto first_plane = [&](std::size_t block) { return begin_x + block * planes / blocks; };

    const auto refuse_first_bad = [&](const std::vector<std::size_t>& first_bad, const char* name,
                                      const double* values, const char* text) {
        const std::size_t cell = *std::min_element(first_bad.begin(), first_bad.end());
        if (cell != kNone) {
            refuse(std::string(name) + " is " + number(values[cell]) + " at " + where(cell) +
                   text + std::to_string(material_id_at(cell)));
        }
    };
    std::vector<std::size_t> bad_enthalpy(blocks, kNone);
    std::vector<std::size_t> bad_temperature(blocks, kNone);
    for_each_block(blocks, workers, [&](std::size_t, std::size_t block) {
        const std::size_t begin = first_plane(block);
        const std::size_t end = first_plane(block + 1);
        bad_enthalpy[block] = first_not_finite(before.enthalpy, begin, end, part);
        bad_temperature[block] = first_not_finite(before.temperature, begin, end, part);
    });
    const char* const in_material = ", which has the material ID ";
    refuse_first_bad(bad_enthalpy, "the old enthalpy_j_per_m3", before.enthalpy, in_material);
    refuse_first_bad(bad_temperature, "the old temperature_k", before.temperature, in_material);

    // Allocated here, before the first value is written.
    std::vector<double> plane_heat(shape_[0]);
    std::vector<Workspace> work;
    work.reserve(workers);
    for (std::size_t worker = 0; worker < workers; ++worker) {
        work.push_back(make_workspace());
    }
    std::vector<std::size_t> first_outside(blocks, kNone);
    for_each_block(blocks, workers, [&](std::size_t worker, std::size_t block) {
        first_outside[block] =
            advance_planes(first_plane(block), first_plane(block + 1), before, after,
                           time_step, part, work[worker], plane_heat.data());
    });
    refuse_first_bad(first_outside, "the new enthalpy_j_per_m3", after.enthalpy,
                     ", which is outside the enthalpy table of the material ID ");
    CompensatedSum outer_heat;
    for (const double heat : plane_heat) {
        outer_heat.add(heat);
    }
    return time_step * outer_heat.value();
}

}  // namespace mrfoundry::native
