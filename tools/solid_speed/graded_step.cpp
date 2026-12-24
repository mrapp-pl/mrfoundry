// The explicit conduction step on a grid of cells of several sizes, for the solver speed study.
//
// graded_grid.py builds the lists that this file works through and derives the scheme. A prototype:
// it is compiled by that module into a scratch directory and called through ctypes.
//
// Cells are numbered level by level, in C order within a level. Faces are stored as RUNS: `count`
// faces whose cells have successive numbers on both sides (or, where one side is 2^shift times
// coarser, successive numbers on the fine side and each coarse number 2^shift times). So most of
// the irregular addressing costs one lookup for a whole row, not one for each cell.
//
// The heat of a face is computed once from both cells, added to one and subtracted from the other.
// Only at the border of two chunks (slabs of the grid normal to x, the unit of work of a thread)
// both sides compute it, by the same operations on the same operands: the same bits.

#include <algorithm>
#include <atomic>
#include <barrier>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <thread>
#include <vector>

namespace {

struct Run {
    std::int32_t lower;  // first cell on the lower side of the faces
    std::int32_t upper;
    std::int32_t count;
    std::uint16_t kind;   // index of area, path factor and contact resistance
    std::uint8_t phase;   // number of the first fine cell within its coarse cell
    std::uint8_t flags;
};
enum Flags : unsigned { kWriteLower = 1, kWriteUpper = 2, kLowerCoarse = 4, kUpperCoarse = 8 };
// Bits 4 to 7 of the flags: log2 of the ratio of the two sizes.

struct Kind {
    double area;
    double path;     // width along the axis over that along x: 1 for cubic cells
    double contact;  // m2 K/W
};

struct Segment {  // successive cells of one level and one material
    std::int64_t begin;
    std::int32_t count;
    std::int16_t level;
    std::int16_t material;
};

struct Outer {
    std::int64_t cell;
    double area;
    double path;
    double temperature;
    double resistance;
};

struct Curves {
    std::int64_t enthalpy_nodes;
    const double* node_temperature;
    const double* node_enthalpy;
    const double* linear;
    const double* quadratic;
    std::int64_t conductivity_nodes;
    const double* conductivity_temperature;
    const double* conductivity;
};

struct Grid {
    std::int64_t chunks;
    const std::int64_t* chunk_run;      // first run of each chunk, and the end
    const std::int64_t* chunk_segment;  // first segment of each chunk, and the end
    const std::int64_t* chunk_outer;
    const Run* runs;
    const Kind* kinds;
    const Segment* segments;
    const Outer* outer;
    const Curves* curves;
    const double* half_width;  // of each level, along x
    const double* volume;      // of each level
    double* enthalpy;
    double* temperature;
    double* path;  // half width over conductivity
    double* rate;  // heat rate into each cell, W
};

constexpr std::int32_t kBuffer = 256;

void half_paths(const Grid& g, std::int64_t chunk) {
    for (std::int64_t s = g.chunk_segment[chunk]; s < g.chunk_segment[chunk + 1]; ++s) {
        const Segment& piece = g.segments[s];
        const Curves& m = g.curves[piece.material];
        const double half = g.half_width[piece.level];
        const double* nodes = m.conductivity_temperature;
        const double* values = m.conductivity;
        const std::int64_t last = m.conductivity_nodes - 1;
        std::int64_t i = 0;
        for (std::int64_t c = piece.begin; c < piece.begin + piece.count; ++c) {
            const double at = g.temperature[c];
            double k;
            if (at <= nodes[0]) {
                k = values[0];
            } else if (at >= nodes[last]) {
                k = values[last];
            } else {
                while (at < nodes[i]) --i;
                while (at >= nodes[i + 1]) ++i;
                k = (values[i + 1] - values[i]) / (nodes[i + 1] - nodes[i]) * (at - nodes[i]) +
                    values[i];
            }
            g.path[c] = half / k;
            g.rate[c] = 0.0;
        }
    }
}

double face_heat(const Grid& g, std::int64_t chunk) {
    double heat[kBuffer];
    for (std::int64_t r = g.chunk_run[chunk]; r < g.chunk_run[chunk + 1]; ++r) {
        const Run& run = g.runs[r];
        const Kind& kind = g.kinds[run.kind];
        const double* t = g.temperature;
        const double* p = g.path;
        double* rate = g.rate;
        const double area = kind.area, factor = kind.path, contact = kind.contact;
        const std::int32_t n = run.count;  // at most kBuffer
        const std::int64_t a = run.lower, b = run.upper;
        if ((run.flags & (kLowerCoarse | kUpperCoarse)) == 0) {
            for (std::int32_t i = 0; i < n; ++i) {
                heat[i] = area / (factor * p[a + i] + contact + factor * p[b + i]) *
                          (t[b + i] - t[a + i]);
            }
            if (run.flags & kWriteLower) {
                for (std::int32_t i = 0; i < n; ++i) rate[a + i] += heat[i];
            }
            if (run.flags & kWriteUpper) {
                for (std::int32_t i = 0; i < n; ++i) rate[b + i] -= heat[i];
            }
            continue;
        }
        const int shift = run.flags >> 4;
        const int low = (run.flags & kLowerCoarse) ? shift : 0;
        const int high = (run.flags & kUpperCoarse) ? shift : 0;
        for (std::int32_t i = 0; i < n; ++i) {
            const std::int64_t l = a + (low ? (run.phase + i) >> low : i);
            const std::int64_t u = b + (high ? (run.phase + i) >> high : i);
            const double q = area / (factor * p[l] + contact + factor * p[u]) * (t[u] - t[l]);
            if (run.flags & kWriteLower) rate[l] += q;
            if (run.flags & kWriteUpper) rate[u] -= q;
        }
    }
    double entered = 0.0;
    for (std::int64_t f = g.chunk_outer[chunk]; f < g.chunk_outer[chunk + 1]; ++f) {
        const Outer& face = g.outer[f];
        const double q = face.area / (face.path * g.path[face.cell] + face.resistance) *
                         (face.temperature - g.temperature[face.cell]);
        g.rate[face.cell] += q;
        entered += q;
    }
    return entered;
}

bool store(const Grid& g, std::int64_t chunk, double time_step) {
    bool inside = true;
    for (std::int64_t s = g.chunk_segment[chunk]; s < g.chunk_segment[chunk + 1]; ++s) {
        const Segment& piece = g.segments[s];
        const Curves& m = g.curves[piece.material];
        const double per_volume = time_step / g.volume[piece.level];
        const double* nodes = m.node_enthalpy;
        const std::int64_t last = m.enthalpy_nodes - 1;
        const double slack = 1e-9 * (nodes[last] - nodes[0]);
        std::int64_t i = 0;
        for (std::int64_t c = piece.begin; c < piece.begin + piece.count; ++c) {
            const double h = g.enthalpy[c] + per_volume * g.rate[c];
            g.enthalpy[c] = h;
            if (!(h >= nodes[0] - slack && h <= nodes[last] + slack)) inside = false;
            if (!(h < nodes[last])) {
                g.temperature[c] = m.node_temperature[last];
                continue;
            }
            const double at = std::max(h, nodes[0]);
            while (at < nodes[i]) --i;
            while (at >= nodes[i + 1]) ++i;
            const double x = (at - nodes[i]) / m.linear[i];
            const double q = m.quadratic[i] / m.linear[i];
            const double root = std::sqrt(std::max(1.0 + 4.0 * q * x, 0.0));
            const double share = std::min(2.0 * x / (1.0 + root), 1.0);
            const double left = m.node_temperature[i], right = m.node_temperature[i + 1];
            g.temperature[c] = share == 1.0 ? right : left + (right - left) * share;
        }
    }
    return inside;
}

}  // namespace

// Takes `steps` steps in place. Returns the heat in J that entered through the outer faces, or NaN
// if an enthalpy left its curve. `seconds` gets the wall time of the steps.
extern "C" double graded_advance(const Grid* grid, double time_step, std::int64_t steps,
                                 std::int64_t threads, double* seconds) {
    const Grid& g = *grid;
    const auto start = std::chrono::steady_clock::now();
    std::vector<double> entered(static_cast<std::size_t>(g.chunks));
    std::atomic<bool> inside{true};
    std::atomic<std::int64_t> next[3];
    for (auto& n : next) n = 0;
    double total = 0.0;
    int phase = 0;
    const auto complete = [&]() noexcept {
        next[phase] = 0;
        if (phase == 2) {
            for (const double q : entered) total += q * time_step;  // in the order of the chunks
        }
        phase = (phase + 1) % 3;
    };
    std::barrier gate(static_cast<std::ptrdiff_t>(threads), complete);
    const auto work = [&]() {
        for (std::int64_t step = 0; step < steps; ++step) {
            for (std::int64_t c; (c = next[0]++) < g.chunks;) half_paths(g, c);
            gate.arrive_and_wait();
            for (std::int64_t c; (c = next[1]++) < g.chunks;) {
                entered[static_cast<std::size_t>(c)] = face_heat(g, c);
            }
            gate.arrive_and_wait();
            for (std::int64_t c; (c = next[2]++) < g.chunks;) {
                if (!store(g, c, time_step)) inside = false;
            }
            gate.arrive_and_wait();
        }
    };
    {
        std::vector<std::jthread> others;
        for (std::int64_t t = 1; t < threads; ++t) others.emplace_back(work);
        work();
    }
    *seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    return inside ? total : std::nan("");
}
