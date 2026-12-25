// A conduction step that leaves out blocks of cells: prototype of the solver speed study.
//
// The scheme, the order of the operations and so the bits of every computed cell are those of
// packages/mrf-native/src/conduction_step.cpp. skip_step.py derives the rules by which a block is
// left out, compiles this file and calls it through ctypes. SI units. Not for production: it does
// not check its inputs beyond what the comparison needs.

#include <algorithm>
#include <atomic>
#include <bit>
#include <cfloat>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <thread>
#include <vector>

static_assert(FLT_EVAL_METHOD == 0);

namespace {

using std::size_t;
constexpr double kInfinity = std::numeric_limits<double>::infinity();
constexpr size_t kEdge = 8;  // of a block, in cells

// The values of skip_step.Rule.
enum Rule : std::int64_t { kAll = 0, kUnchanged = 1, kUniform = 2, kClosed = 3, kAccount = 4 };

// Bits of a flag byte: some bit of H or T in the block changed, and some bit of T changed in its
// layer at the lower or upper side of an axis.
constexpr std::uint8_t kInside = 1;
constexpr std::uint8_t layer_bit(size_t axis, bool upper) {
    return static_cast<std::uint8_t>(2U << (2 * axis + (upper ? 1 : 0)));
}

struct Material {
    std::vector<double> node_t, node_h, linear, curvature, k_t, k, k_slope;
    double lowest = 0.0, highest = 0.0;
};
struct FaceGroup {
    double area, width, temperature, resistance;
};
struct OuterFace {
    size_t cell, group;
};

class CompensatedSum {
public:
    void add(double value) noexcept {
        const double next = total_ + value;
        lost_ += std::abs(total_) >= std::abs(value) ? (total_ - next) + value
                                                     : (value - next) + total_;
        total_ = next;
    }
    double value() const noexcept { return total_ + lost_; }

private:
    double total_ = 0.0, lost_ = 0.0;
};

size_t segment_of(const std::vector<double>& nodes, double at, size_t guess) noexcept {
    if (guess + 1 < nodes.size() && nodes[guess] <= at && at < nodes[guess + 1]) {
        return guess;
    }
    const auto after = std::upper_bound(nodes.begin(), nodes.end(), at);
    return std::min(static_cast<size_t>(after - nodes.begin()) - 1, nodes.size() - 2);
}

double temperature_at(const Material& m, double enthalpy, size_t& segment) noexcept {
    if (enthalpy >= m.node_h.back()) {
        return m.node_t.back();
    }
    const double at = std::max(enthalpy, m.node_h.front());
    segment = segment_of(m.node_h, at, segment);
    const double r = (at - m.node_h[segment]) / m.linear[segment];
    const double q = m.curvature[segment];
    const double root = std::sqrt(std::max(1.0 + 4.0 * q * r, 0.0));
    const double s = std::min(2.0 * r / (1.0 + root), 1.0);
    const double left = m.node_t[segment], right = m.node_t[segment + 1];
    return s == 1.0 ? right : left + (right - left) * s;
}

bool same_bits(double a, double b) noexcept {
    return std::bit_cast<std::uint64_t>(a) == std::bit_cast<std::uint64_t>(b);
}

struct Row {
    const std::uint8_t* id;
    const double* k;
    const double* t;
};

struct Work {
    std::vector<double> k;  // (kEdge + 2) x (kEdge + 2) rows of nz + 2
    std::vector<double> contact, x_upper, y_upper, z_heat, rate, x_heat, y_lower;
};

struct Step {
    size_t shape[3], blocks[3], cells = 0, block_count = 0;
    std::vector<std::uint8_t> ids;
    double volume = 0.0, area[3], half[3];
    Material materials[256];
    std::vector<double> contact;
    size_t contact_size = 0;
    std::vector<FaceGroup> groups;
    std::vector<OuterFace> faces;
    std::vector<size_t> row_first_face;

    // What is remembered between two steps: 1 byte for each block and rule, no cell values.
    std::vector<std::uint8_t> changed, awake;
    std::vector<double> reference_t;
    double proven_step = -1.0;  // the flags hold for steps up to this length
    const double* expected_old = nullptr;
    const double* expected_new = nullptr;

    size_t at(size_t x, size_t y, size_t z) const { return (x * shape[1] + y) * shape[2] + z; }
    size_t block_at(size_t x, size_t y, size_t z) const {
        return (x * blocks[1] + y) * blocks[2] + z;
    }

    double conductivity(std::uint8_t id, double t, size_t& segment) const {
        if (id == 0) {
            return kInfinity;
        }
        const Material& m = materials[id];
        if (t <= m.k_t.front()) {
            return m.k.front();
        }
        if (t >= m.k_t.back()) {
            return m.k.back();
        }
        segment = segment_of(m.k_t, t, segment);
        return m.k_slope[segment] * (t - m.k_t[segment]) + m.k[segment];
    }

    void face_heat(const Row& low, const Row& high, size_t axis, size_t count, double* r,
                   double* heat) const {
        for (size_t i = 0; i < count; ++i) {
            r[i] = contact[low.id[i] * contact_size + high.id[i]];
        }
        const double a = area[axis], h = half[axis];
        for (size_t i = 0; i < count; ++i) {
            const double conductance = a / (h / low.k[i] + r[i] + h / high.k[i]);
            const double through = conductance * (high.t[i] - low.t[i]);
            heat[i] = conductance > 0.0 ? through : 0.0;
        }
    }

    Work make_work() const {
        const size_t row = shape[2] + 2;
        const std::vector<double> one(row), rows(kEdge * row);
        return {std::vector<double>((kEdge + 2) * (kEdge + 2) * row), one, one, one, one, one,
                rows, one};
    }

    // For every block 1 if the block beside it on that side is awake or the grid ends.
    bool beside_awake(size_t bx, size_t by, size_t bz, size_t axis, bool upper) const {
        size_t b[3] = {bx, by, bz};
        if (upper ? b[axis] + 1 == blocks[axis] : b[axis] == 0) {
            return true;  // no cell there: nothing to close
        }
        b[axis] += upper ? 1 : static_cast<size_t>(-1);
        return awake[block_at(b[0], b[1], b[2])] != 0;
    }

    // Computes the blocks bz0 to bz1 - 1 of a column of blocks. `close`: no heat passes to a block
    // that is left out. `track`: write the flags. Returns false if an enthalpy left its table.
    bool compute(size_t bx, size_t by, size_t bz0, size_t bz1, const double* h_old,
                 const double* t_old, double* h_new, double* t_new, double c, bool close,
                 bool track, Work& w) {
        const size_t nx = shape[0], ny = shape[1], nz = shape[2], row = nz + 2;
        const size_t x0 = bx * kEdge, x1 = std::min(nx, x0 + kEdge);
        const size_t y0 = by * kEdge, y1 = std::min(ny, y0 + kEdge);
        const size_t z0 = bz0 * kEdge, z1 = std::min(nz, bz1 * kEdge), n = z1 - z0;
        size_t segment = 0;
        const auto k_row = [&](size_t x, size_t y) {  // indices + 1, so that a halo fits
            return w.k.data() + ((x + 1 - x0) * (kEdge + 2) + (y + 1 - y0)) * row + 1;
        };
        const auto fill = [&](size_t x, size_t y, size_t from, size_t to) {
            const size_t first = at(x, y, 0);
            double* k = k_row(x, y);
            for (size_t z = from; z < to; ++z) {
                k[z] = conductivity(ids[first + z], t_old[first + z], segment);
            }
        };
        for (size_t x = x0; x < x1; ++x) {
            for (size_t y = y0; y < y1; ++y) {
                fill(x, y, z0 == 0 ? 0 : z0 - 1, std::min(nz, z1 + 1));
            }
            if (y0 > 0) fill(x, y0 - 1, z0, z1);
            if (y1 < ny) fill(x, y1, z0, z1);
        }
        for (size_t y = y0; y < y1; ++y) {
            if (x0 > 0) fill(x0 - 1, y, z0, z1);
            if (x1 < nx) fill(x1, y, z0, z1);
        }
        const auto cells = [&](size_t x, size_t y, size_t z) -> Row {
            const size_t cell = at(x, y, z);
            return {ids.data() + cell, k_row(x, y) + z, t_old + cell};
        };
        const auto shut = [&](double* heat, size_t axis, bool upper) {
            for (size_t bz = bz0; close && bz < bz1; ++bz) {
                if (!beside_awake(bx, by, bz, axis, upper)) {
                    std::fill(heat + bz * kEdge - z0, heat + std::min(nz, (bz + 1) * kEdge) - z0,
                              0.0);
                }
            }
        };
        for (size_t y = y0; y < y1; ++y) {
            double* heat = w.x_heat.data() + (y - y0) * row;
            if (x0 > 0) {
                face_heat(cells(x0 - 1, y, z0), cells(x0, y, z0), 0, n, w.contact.data(), heat);
                shut(heat, 0, false);
            } else {
                std::fill_n(heat, n, 0.0);
            }
        }
        bool inside_table = true;
        const bool shut_low = close && !beside_awake(bx, by, bz0, 2, false);
        const bool shut_high = close && !beside_awake(bx, by, bz1 - 1, 2, true);
        std::uint8_t* flags = changed.data() + block_at(bx, by, 0);
        if (track) {
            std::fill(flags + bz0, flags + bz1, std::uint8_t{0});
        }
        for (size_t x = x0; x < x1; ++x) {
            if (y0 > 0) {
                face_heat(cells(x, y0 - 1, z0), cells(x, y0, z0), 1, n, w.contact.data(),
                          w.y_lower.data());
                shut(w.y_lower.data(), 1, false);
            } else {
                std::fill_n(w.y_lower.data(), n, 0.0);
            }
            for (size_t y = y0; y < y1; ++y) {
                const Row here = cells(x, y, z0);
                const size_t first = at(x, y, z0);
                double *rate = w.rate.data(), *x_low = w.x_heat.data() + (y - y0) * row;
                double *x_up = w.x_upper.data(), *y_up = w.y_upper.data();
                if (x + 1 < nx) {
                    face_heat(here, cells(x + 1, y, z0), 0, n, w.contact.data(), x_up);
                    if (x + 1 == x1) shut(x_up, 0, true);
                } else {
                    std::fill_n(x_up, n, 0.0);
                }
                for (size_t z = 0; z < n; ++z) {
                    rate[z] = x_up[z] - x_low[z];
                    x_low[z] = x_up[z];
                }
                if (y + 1 < ny) {
                    face_heat(here, cells(x, y + 1, z0), 1, n, w.contact.data(), y_up);
                    if (y + 1 == y1) shut(y_up, 1, true);
                } else {
                    std::fill_n(y_up, n, 0.0);
                }
                const double* y_low = w.y_lower.data();
                for (size_t z = 0; z < n; ++z) {
                    rate[z] = rate[z] + y_up[z] - y_low[z];
                }
                std::swap(w.y_lower, w.y_upper);

                // z_heat[i] is the heat through the face below cell z0 + i.
                double* zh = w.z_heat.data();
                const size_t below = z0 == 0 ? 0 : 1, above = z1 < nz ? 1 : 0;
                zh[0] = 0.0;
                zh[n] = 0.0;
                face_heat(cells(x, y, z0 - below), cells(x, y, z0 - below + 1), 2,
                          n - 1 + below + above, w.contact.data(), zh + 1 - below);
                if (shut_low) zh[0] = 0.0;
                if (shut_high) zh[n] = 0.0;
                if (z0 == 0) {
                    rate[0] += zh[1];
                } else {
                    rate[0] = rate[0] + zh[1] - zh[0];
                }
                for (size_t z = 1; z < n; ++z) {
                    rate[z] = rate[z] + zh[z + 1] - zh[z];
                }
                for (size_t f = row_first_face[x * ny + y]; f < row_first_face[x * ny + y + 1];
                     ++f) {
                    const size_t z = faces[f].cell - at(x, y, 0);
                    if (z >= z0 && z < z1) {
                        rate[z - z0] += outer_heat(faces[f], t_old, segment);
                    }
                }
                for (size_t z = 0; z < n; ++z) {
                    h_new[first + z] = h_old[first + z] + c * rate[z];
                }
                for (size_t z = 0; z < n; ++z) {
                    const size_t cell = first + z;
                    const std::uint8_t id = ids[cell];
                    if (id == 0) {
                        h_new[cell] = 0.0;
                        t_new[cell] = 0.0;
                        continue;
                    }
                    const Material& m = materials[id];
                    if (!(h_new[cell] >= m.lowest && h_new[cell] <= m.highest)) {
                        inside_table = false;
                        t_new[cell] = 0.0;
                        continue;
                    }
                    t_new[cell] = temperature_at(m, h_new[cell], segment);
                }
                if (track) {
                    for (size_t bz = bz0; bz < bz1; ++bz) {
                        flags[bz] |= row_flags(x, y, bz, x == x0, x + 1 == x1, y == y0,
                                               y + 1 == y1, h_old, t_old, h_new, t_new);
                    }
                }
            }
        }
        return inside_table;
    }

    double outer_heat(const OuterFace& face, const double* t_old, size_t& segment) const {
        const FaceGroup& g = groups[face.group];
        const double k = conductivity(ids[face.cell], t_old[face.cell], segment);
        const double conductance = g.area / (g.width / (2.0 * k) + g.resistance);
        return conductance * (g.temperature - t_old[face.cell]);
    }

    std::uint8_t row_flags(size_t x, size_t y, size_t bz, bool x_low, bool x_high, bool y_low,
                           bool y_high, const double* h_old, const double* t_old,
                           const double* h_new, const double* t_new) const {
        const size_t first = at(x, y, bz * kEdge);
        const size_t n = std::min(shape[2], (bz + 1) * kEdge) - bz * kEdge;
        std::uint64_t dh = 0, dt = 0;
        const auto bits = [](double a, double b) {
            return std::bit_cast<std::uint64_t>(a) ^ std::bit_cast<std::uint64_t>(b);
        };
        for (size_t z = first; z < first + n; ++z) {
            dh |= bits(h_old[z], h_new[z]);
            dt |= bits(t_old[z], t_new[z]);
        }
        std::uint8_t flag = (dh | dt) != 0 ? kInside : 0;
        if (dt != 0) {
            if (x_low) flag |= layer_bit(0, false);
            if (x_high) flag |= layer_bit(0, true);
            if (y_low) flag |= layer_bit(1, false);
            if (y_high) flag |= layer_bit(1, true);
            if (bits(t_old[first], t_new[first]) != 0) flag |= layer_bit(2, false);
            if (bits(t_old[first + n - 1], t_new[first + n - 1]) != 0) flag |= layer_bit(2, true);
        }
        return flag;
    }

    template <class Visit>
    void for_block_cells(size_t bx, size_t by, size_t bz, const Visit& visit) const {
        const size_t z = bz * kEdge, n = std::min(shape[2], z + kEdge) - z;
        for (size_t x = bx * kEdge; x < std::min(shape[0], (bx + 1) * kEdge); ++x) {
            for (size_t y = by * kEdge; y < std::min(shape[1], (by + 1) * kEdge); ++y) {
                visit(x, y, at(x, y, z), n);
            }
        }
    }

    // Marks the blocks beside those with a flagged layer, and those flagged inside.
    void wake_from_flags(bool keep) {
        if (!keep) {
            std::fill(awake.begin(), awake.end(), std::uint8_t{0});
        }
        const size_t stride[3] = {blocks[1] * blocks[2], blocks[2], 1};
        for (size_t b = 0; b < block_count; ++b) {
            const std::uint8_t flag = changed[b];
            if (flag == 0) {
                continue;
            }
            awake[b] = 1;
            const size_t position[3] = {b / stride[0], b / stride[1] % blocks[1], b % blocks[2]};
            for (size_t axis = 0; axis < 3; ++axis) {
                if ((flag & layer_bit(axis, false)) && position[axis] > 0) {
                    awake[b - stride[axis]] = 1;
                }
                if ((flag & layer_bit(axis, true)) && position[axis] + 1 < blocks[axis]) {
                    awake[b + stride[axis]] = 1;
                }
            }
        }
    }

    // Flags of a block by the distance of T from the reference temperature of the block.
    std::uint8_t warm_flags(size_t bx, size_t by, size_t bz, const double* t, double tolerance,
                            double reference) const {
        std::uint8_t flag = 0;
        for_block_cells(bx, by, bz, [&](size_t x, size_t y, size_t first, size_t n) {
            for (size_t z = 0; z < n; ++z) {
                if (ids[first + z] == 0 || std::abs(t[first + z] - reference) <= tolerance) {
                    continue;
                }
                flag |= kInside;
                if (x % kEdge == 0) flag |= layer_bit(0, false);
                if (x % kEdge == kEdge - 1) flag |= layer_bit(0, true);
                if (y % kEdge == 0) flag |= layer_bit(1, false);
                if (y % kEdge == kEdge - 1) flag |= layer_bit(1, true);
                if (z == 0) flag |= layer_bit(2, false);
                if (z == kEdge - 1) flag |= layer_bit(2, true);
            }
        });
        return flag;
    }

    // The rule that remembers nothing: true if T has the same bits in all cells of the block and
    // of its layer of face neighbors, and if no outer face lets heat pass.
    bool uniform(size_t bx, size_t by, size_t bz, const double* t) const {
        const size_t lo[3] = {bx * kEdge, by * kEdge, bz * kEdge};
        size_t hi[3];
        for (size_t a = 0; a < 3; ++a) {
            hi[a] = std::min(shape[a], lo[a] + kEdge);
        }
        const double value = t[at(lo[0], lo[1], lo[2])];
        const auto differs = [&](size_t x, size_t y, size_t from, size_t to) {
            std::uint64_t bits = 0;
            const double* row = t + at(x, y, 0);
            for (size_t z = from; z < to; ++z) {
                bits |= std::bit_cast<std::uint64_t>(row[z]) ^ std::bit_cast<std::uint64_t>(value);
            }
            return bits != 0;
        };
        if (!std::isfinite(value)) {
            return false;
        }
        for (size_t x = lo[0]; x < hi[0]; ++x) {
            for (size_t y = lo[1]; y < hi[1]; ++y) {
                if (differs(x, y, lo[2] == 0 ? 0 : lo[2] - 1, std::min(shape[2], hi[2] + 1))) {
                    return false;
                }
                const size_t line = x * shape[1] + y;
                for (size_t f = row_first_face[line]; f < row_first_face[line + 1]; ++f) {
                    const size_t z = faces[f].cell - at(x, y, 0);
                    if (z >= lo[2] && z < hi[2] && groups[faces[f].group].temperature != value) {
                        return false;
                    }
                }
            }
            if ((lo[1] > 0 && differs(x, lo[1] - 1, lo[2], hi[2])) ||
                (hi[1] < shape[1] && differs(x, hi[1], lo[2], hi[2]))) {
                return false;
            }
        }
        for (size_t y = lo[1]; y < hi[1]; ++y) {
            if ((lo[0] > 0 && differs(lo[0] - 1, y, lo[2], hi[2])) ||
                (hi[0] < shape[0] && differs(hi[0], y, lo[2], hi[2]))) {
                return false;
            }
        }
        return true;
    }

    // Heat from awake blocks into the cells of a block that is left out: into H, while T waits.
    void add_account(size_t bx, size_t by, size_t bz, const double* t, double* h, double c) const {
        size_t segment = 0;
        std::uint8_t sides = 0;
        for (size_t axis = 0; axis < 3; ++axis) {
            const size_t b[3] = {bx, by, bz};
            if (b[axis] > 0 && beside_awake(bx, by, bz, axis, false)) {
                sides |= layer_bit(axis, false);
            }
            if (b[axis] + 1 < blocks[axis] && beside_awake(bx, by, bz, axis, true)) {
                sides |= layer_bit(axis, true);
            }
        }
        if (sides == 0) {
            return;
        }
        const size_t stride[3] = {shape[1] * shape[2], shape[2], 1};
        const auto through = [&](size_t low, size_t axis) {
            const size_t high = low + stride[axis];
            const double k_low = conductivity(ids[low], t[low], segment);
            const double k_high = conductivity(ids[high], t[high], segment);
            double r = 0.0, heat = 0.0;
            face_heat({&ids[low], &k_low, &t[low]}, {&ids[high], &k_high, &t[high]}, axis, 1, &r,
                      &heat);
            return heat;
        };
        for_block_cells(bx, by, bz, [&](size_t x, size_t y, size_t first, size_t n) {
            for (size_t z = 0; z < n; ++z) {
                const size_t p[3] = {x, y, bz * kEdge + z};
                double rate = 0.0;
                bool any = false;
                for (size_t axis = 0; axis < 3; ++axis) {
                    if ((sides & layer_bit(axis, false)) && p[axis] % kEdge == 0) {
                        rate -= through(first + z - stride[axis], axis);
                        any = true;
                    }
                    if ((sides & layer_bit(axis, true)) && p[axis] % kEdge == kEdge - 1) {
                        rate += through(first + z, axis);
                        any = true;
                    }
                }
                if (any && ids[first + z] != 0) {
                    h[first + z] += c * rate;
                }
            }
        });
    }
};

}  // namespace

extern "C" {

// `curves` holds for each material: ID, nodes, points of the conductivity, enthalpy rounding, then
// the node temperatures and enthalpies, the linear and quadratic terms of the segments, and the
// temperatures and values of the conductivity. `outer` holds for each face: cell and group.
void* skip_new(const std::int64_t* shape, const std::uint8_t* ids, const double* spacing,
               std::int64_t materials, const double* curves, const double* contact,
               std::int64_t contact_size, std::int64_t groups, const double* group_values,
               std::int64_t face_count, const std::int64_t* outer) {
    auto* s = new Step;
    s->cells = 1;
    s->block_count = 1;
    s->volume = spacing[0] * spacing[1] * spacing[2];
    for (size_t a = 0; a < 3; ++a) {
        s->shape[a] = static_cast<size_t>(shape[a]);
        s->blocks[a] = (s->shape[a] + kEdge - 1) / kEdge;
        s->cells *= s->shape[a];
        s->block_count *= s->blocks[a];
        s->area[a] = s->volume / spacing[a];
        s->half[a] = spacing[a] / 2.0;
    }
    s->ids.assign(ids, ids + s->cells);
    for (std::int64_t i = 0; i < materials; ++i) {
        Material& m = s->materials[static_cast<size_t>(curves[0])];
        const auto nodes = static_cast<size_t>(curves[1]), points = static_cast<size_t>(curves[2]);
        const double rounding = curves[3];
        curves += 4;
        const auto take = [&](std::vector<double>& into, size_t count) {
            into.assign(curves, curves + count);
            curves += count;
        };
        take(m.node_t, nodes);
        take(m.node_h, nodes);
        take(m.linear, nodes - 1);
        take(m.curvature, nodes - 1);  // the quadratic terms, divided below
        for (size_t j = 0; j + 1 < nodes; ++j) {
            m.curvature[j] /= m.linear[j];
        }
        take(m.k_t, points);
        take(m.k, points);
        for (size_t j = 0; j + 1 < points; ++j) {
            m.k_slope.push_back((m.k[j + 1] - m.k[j]) / (m.k_t[j + 1] - m.k_t[j]));
        }
        m.lowest = m.node_h.front() - rounding;
        m.highest = m.node_h.back() + rounding;
    }
    s->contact_size = static_cast<size_t>(contact_size);
    s->contact.assign(contact, contact + contact_size * contact_size);
    for (std::int64_t g = 0; g < groups; ++g) {
        const auto axis = static_cast<size_t>(group_values[3 * g]);
        s->groups.push_back({s->area[axis], 2.0 * s->half[axis], group_values[3 * g + 1],
                             group_values[3 * g + 2]});
    }
    for (std::int64_t f = 0; f < face_count; ++f) {
        s->faces.push_back(
            {static_cast<size_t>(outer[2 * f]), static_cast<size_t>(outer[2 * f + 1])});
    }
    std::sort(s->faces.begin(), s->faces.end(), [](const OuterFace& a, const OuterFace& b) {
        return a.cell != b.cell ? a.cell < b.cell : a.group < b.group;
    });
    size_t face = 0;
    for (size_t line = 0; line <= s->shape[0] * s->shape[1]; ++line) {
        while (face < s->faces.size() && s->faces[face].cell < line * s->shape[2]) {
            ++face;
        }
        s->row_first_face.push_back(face);
    }
    s->changed.assign(s->block_count, 0);
    s->awake.assign(s->block_count, 1);
    s->reference_t.assign(s->block_count, 0.0);
    return s;
}

void skip_delete(void* step) { delete static_cast<Step*>(step); }

const std::uint8_t* skip_awake(void* step) { return static_cast<Step*>(step)->awake.data(); }

// One step. `write` = 0 leaves a block that is left out as it is in `new` when that is known to be
// right. `counts` gets the computed cells and the cells that were copied. Returns the outer heat,
// or NaN when an enthalpy left its table.
double skip_advance(void* step, std::int64_t rule, double tolerance, std::int64_t write,
                    std::int64_t threads, const double* h_old, const double* t_old, double* h_new,
                    double* t_new, double dt, std::int64_t* counts) {
    Step& s = *static_cast<Step*>(step);
    const double c = dt / s.volume;
    const bool tolerant = rule == kClosed || rule == kAccount;
    const bool known = s.expected_old == h_old;  // `old` is what the last step wrote
    const bool both_known = known && s.expected_new == h_new;
    const size_t columns = s.blocks[0] * s.blocks[1], bz_count = s.blocks[2];
    const auto each_column = [&](const auto& body) {
        const size_t workers = std::min(static_cast<size_t>(threads), columns);
        std::atomic<size_t> next{0};
        const auto run = [&] {
            for (size_t i = next++; i < columns; i = next++) {
                body(i / s.blocks[1], i % s.blocks[1]);
            }
        };
        std::vector<std::jthread> others;
        for (size_t i = 1; i < workers; ++i) {
            others.emplace_back(run);
        }
        run();
    };

    // Which blocks to compute.
    if (rule == kAll) {
        std::fill(s.awake.begin(), s.awake.end(), std::uint8_t{1});
    } else if (rule == kUnchanged) {
        if (known && dt <= s.proven_step) {
            s.wake_from_flags(false);
        } else {
            std::fill(s.awake.begin(), s.awake.end(), std::uint8_t{1});
        }
    } else if (rule == kUniform) {
        each_column([&](size_t bx, size_t by) {
            for (size_t bz = 0; bz < bz_count; ++bz) {
                s.awake[s.block_at(bx, by, bz)] = s.uniform(bx, by, bz, t_old) ? 0 : 1;
            }
        });
    } else if (s.proven_step < 0.0) {  // the first step of a run sets the references
        for (size_t b = 0; b < s.block_count; ++b) {
            const size_t bx = b / (s.blocks[1] * bz_count), by = b / bz_count % s.blocks[1];
            const size_t bz = b % bz_count;
            s.reference_t[b] = t_old[s.at(bx * kEdge, by * kEdge, bz * kEdge)];
            s.awake[b] = 0;
            // Outer faces at another temperature keep a block awake.
            s.for_block_cells(bx, by, bz, [&](size_t x, size_t y, size_t first, size_t n) {
                const size_t line = x * s.shape[1] + y;
                for (size_t f = s.row_first_face[line]; f < s.row_first_face[line + 1]; ++f) {
                    if (s.faces[f].cell >= first && s.faces[f].cell < first + n &&
                        std::abs(s.groups[s.faces[f].group].temperature - s.reference_t[b]) >
                            tolerance) {
                        s.awake[b] = 1;
                    }
                }
            });
        }
        const double cold = *std::min_element(s.reference_t.begin(), s.reference_t.end());
        for (size_t b = 0; b < s.block_count; ++b) {
            s.changed[b] = s.warm_flags(b / (s.blocks[1] * bz_count), b / bz_count % s.blocks[1],
                                        b % bz_count, t_old, tolerance, cold);
            s.reference_t[b] = cold;
        }
        s.wake_from_flags(true);
    }

    std::atomic<bool> inside_table{true};
    std::atomic<std::int64_t> computed{0}, copied{0};
    each_column([&](size_t bx, size_t by) {
        thread_local Work work;
        if (work.contact.size() != s.shape[2] + 2) {
            work = s.make_work();
        }
        const size_t area = (std::min(s.shape[0], (bx + 1) * kEdge) - bx * kEdge) *
                            (std::min(s.shape[1], (by + 1) * kEdge) - by * kEdge);
        std::int64_t mine = 0, moved = 0;
        for (size_t bz = 0; bz < bz_count;) {
            size_t end = bz + 1;
            const bool on = s.awake[s.block_at(bx, by, bz)] != 0;
            while (end < bz_count && (s.awake[s.block_at(bx, by, end)] != 0) == on) {
                ++end;
            }
            const size_t size =
                area * (std::min(s.shape[2], end * kEdge) - bz * kEdge);
            if (on) {
                if (!s.compute(bx, by, bz, end, h_old, t_old, h_new, t_new, c, rule == kClosed,
                               rule == kUnchanged, work)) {
                    inside_table = false;
                }
                mine += static_cast<std::int64_t>(size);
                bz = end;
                continue;
            }
            for (size_t b = bz; b < end; ++b) {
                if (write != 0 || !both_known || rule == kAccount || rule == kUniform) {
                    s.for_block_cells(bx, by, b, [&](size_t, size_t, size_t first, size_t n) {
                        if (rule != kUniform) {
                            std::memcpy(h_new + first, h_old + first, n * sizeof(double));
                            std::memcpy(t_new + first, t_old + first, n * sizeof(double));
                            return;
                        }
                        // T(H) again: H can differ between materials, and T(H) from the old T.
                        size_t segment = 0;
                        for (size_t z = first; z < first + n; ++z) {
                            h_new[z] = s.ids[z] == 0 ? 0.0 : h_old[z] + 0.0;  // -0.0 becomes 0.0
                            const bool again = z > first && s.ids[z] == s.ids[z - 1] &&
                                               same_bits(h_old[z], h_old[z - 1]);
                            t_new[z] = again ? t_new[z - 1]
                                       : s.ids[z] == 0
                                           ? 0.0
                                           : temperature_at(s.materials[s.ids[z]], h_old[z],
                                                            segment);
                        }
                    });
                    moved += static_cast<std::int64_t>(
                        area * (std::min(s.shape[2], (b + 1) * kEdge) - b * kEdge));
                }
                if (rule == kAccount) {
                    s.add_account(bx, by, b, t_old, h_new, c);
                }
            }
            bz = end;
        }
        computed += mine;
        copied += moved;
    });

    // The outer heat, over all faces and in the order of the native step, so with its bits.
    CompensatedSum total;
    size_t segment = 0, face = 0;
    const size_t plane = s.shape[1] * s.shape[2];
    for (size_t x = 0; x < s.shape[0]; ++x) {
        CompensatedSum sum;
        for (; face < s.faces.size() && s.faces[face].cell < (x + 1) * plane; ++face) {
            const size_t cell = s.faces[face].cell;
            if (tolerant && s.awake[s.block_at(x / kEdge, cell / s.shape[2] % s.shape[1] / kEdge,
                                               cell % s.shape[2] / kEdge)] == 0) {
                continue;  // no heat enters a block that is left out
            }
            sum.add(s.outer_heat(s.faces[face], t_old, segment));
        }
        total.add(sum.value());
    }

    if (tolerant) {
        const std::vector<std::uint8_t> before = s.awake;
        each_column([&](size_t bx, size_t by) {
            for (size_t bz = 0; bz < bz_count; ++bz) {
                const size_t b = s.block_at(bx, by, bz);
                s.changed[b] = before[b] == 0 ? 0
                                              : s.warm_flags(bx, by, bz, t_new, tolerance,
                                                             s.reference_t[b]);
            }
        });
        s.wake_from_flags(true);
        for (size_t b = 0; rule == kAccount && b < s.block_count; ++b) {
            if (s.awake[b] != 0 && before[b] == 0) {  // the account becomes temperature
                s.for_block_cells(b / (s.blocks[1] * bz_count), b / bz_count % s.blocks[1],
                                  b % bz_count, [&](size_t, size_t, size_t first, size_t n) {
                                      for (size_t z = first; z < first + n; ++z) {
                                          if (s.ids[z] != 0) {
                                              t_new[z] = temperature_at(s.materials[s.ids[z]],
                                                                        h_new[z], segment);
                                          }
                                      }
                                  });
            }
        }
    }
    s.proven_step = dt;
    s.expected_old = h_new;
    s.expected_new = h_old;
    counts[0] = computed;
    counts[1] = copied;
    return inside_table ? dt * total.value() : std::numeric_limits<double>::quiet_NaN();
}
}
