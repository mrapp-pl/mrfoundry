// Local time steps on a grid of cells of several sizes: the kernel behind graded_local.py, which
// builds the lists and derives the method. A prototype for the solver speed study.
//
// A cell has a SIZE (its edge is 2^size base cells) and a LEVEL (its step is 2^level ticks). A
// face belongs to the lower level of its two cells and is computed at the start of each step of
// that level. Its heat rate q goes
//
//   to a cell of the same level   into rate[c], which is constant during the step of the cell;
//   to a cell of a higher level   as 2^(level of the face) * q into acc[], and into flow[] of that
//                                 level, to know which part of acc has yet to pass.
//
// At the end of its step a cell takes H += tick / V * (acc + 2^level * rate). The products with
// powers of two are exact, so both cells of a face get the same number.
//
// A chunk (a slab normal to x) is the unit of work. It writes only to its own cells; a face between
// two chunks is computed by both, with the same operations. No result depends on the threads.
// With all levels zero the operations are those of graded_step.cpp.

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
    std::uint16_t kind;
    std::uint8_t phase;  // number of the first small cell within its large cell
    std::uint8_t flags;
    std::int32_t acc;   // slot of the first cell of the higher level, or -1
    std::int32_t flow;  // the same for flow, or -1
};
enum Flags : unsigned {
    kWriteLower = 1,
    kWriteUpper = 2,
    kLowerLarge = 4,
    kUpperLarge = 8,
    kLowerSlow = 16,  // the lower cell has the higher level
    kUpperSlow = 32,
};
// Bits 6 and 7 of the flags: log2 of the ratio of the two sizes.

struct Kind {
    double area;
    double path;
    double contact;  // m2 K/W
};

struct Piece {  // successive cells of one size, level, material and set of faster neighbors
    std::int64_t begin;
    std::int32_t count;
    std::int16_t size;
    std::int16_t material;
    std::int32_t level;
    std::int32_t acc;  // slot of the first cell, or -1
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
    std::int64_t levels;
    std::int64_t caller_ticks;
    std::int64_t phase;  // ticks since all cells were at the same time
    std::int64_t updates;
    std::int64_t refreshed;
    // Each index has levels entries for a chunk, chunk by chunk, and the end.
    const std::int64_t* run_index;
    const std::int64_t* piece_index;
    const std::int64_t* near_index;  // by the lowest level beside the cells
    const std::int64_t* outer_index;
    const std::int64_t* flow_index;
    const Run* runs;
    const Piece* pieces;
    const std::int32_t* near;        // numbers of pieces with faster neighbors
    const std::int32_t* piece_flow;  // [piece][level]: slot in flow, or -1
    const Outer* outer;
    const Kind* kinds;
    const Curves* curves;
    const double* half_width;  // of each size
    const double* volume;
    double* enthalpy;     // at the start of the step of each cell
    double* temperature;  // what the neighbors see
    double* path;         // half width over conductivity
    double* rate;
    double* acc;
    double* flow;
    double* outer_rate;
};

constexpr std::int32_t kBuffer = 256;

struct Places {  // the segments found last
    std::int64_t heat = 0, conduction = 0;
};

inline double temperature_at(const Curves& m, double h, std::int64_t& i) noexcept {
    const double* nodes = m.node_enthalpy;
    const std::int64_t last = m.enthalpy_nodes - 1;
    if (!(h < nodes[last])) return m.node_temperature[last];
    const double at = std::max(h, nodes[0]);
    while (at < nodes[i]) --i;
    while (at >= nodes[i + 1]) ++i;
    const double x = (at - nodes[i]) / m.linear[i];
    const double q = m.quadratic[i] / m.linear[i];
    const double root = std::sqrt(std::max(1.0 + 4.0 * q * x, 0.0));
    const double share = std::min(2.0 * x / (1.0 + root), 1.0);
    const double left = m.node_temperature[i], right = m.node_temperature[i + 1];
    return share == 1.0 ? right : left + (right - left) * share;
}

inline double conductivity_at(const Curves& m, double at, std::int64_t& i) noexcept {
    const double* nodes = m.conductivity_temperature;
    const double* values = m.conductivity;
    const std::int64_t last = m.conductivity_nodes - 1;
    if (at <= nodes[0]) return values[0];
    if (at >= nodes[last]) return values[last];
    while (at < nodes[i]) --i;
    while (at >= nodes[i + 1]) ++i;
    return (values[i + 1] - values[i]) / (nodes[i + 1] - nodes[i]) * (at - nodes[i]) + values[i];
}

inline void show(const Grid& g, const Piece& piece, std::int64_t c, double h, Places& at) noexcept {
    const Curves& m = g.curves[piece.material];
    const double t = temperature_at(m, h, at.heat);
    g.temperature[c] = t;
    g.path[c] = g.half_width[piece.size] / conductivity_at(m, t, at.conduction);
}

void run_heat(const Grid& g, const Run& run, double ticks) noexcept {
    double heat[kBuffer];
    const Kind& kind = g.kinds[run.kind];
    const double* t = g.temperature;
    const double* p = g.path;
    const double area = kind.area, factor = kind.path, contact = kind.contact;
    const std::int32_t n = run.count;  // at most kBuffer
    const std::int64_t a = run.lower, b = run.upper;
    const int shift = run.flags >> 6;
    const int low = (run.flags & kLowerLarge) ? shift : 0;
    const int high = (run.flags & kUpperLarge) ? shift : 0;
    if (shift == 0) {
        for (std::int32_t i = 0; i < n; ++i) {
            heat[i] = area / (factor * p[a + i] + contact + factor * p[b + i]) *
                      (t[b + i] - t[a + i]);
        }
    } else {
        for (std::int32_t i = 0; i < n; ++i) {
            const std::int64_t l = a + (low ? (run.phase + i) >> low : i);
            const std::int64_t u = b + (high ? (run.phase + i) >> high : i);
            heat[i] = area / (factor * p[l] + contact + factor * p[u]) * (t[u] - t[l]);
        }
    }
    const auto give = [&](bool slow, std::int64_t first, int by, auto sign) {
        if (!slow) {
            double* rate = g.rate + first;
            if (by == 0) {
                for (std::int32_t i = 0; i < n; ++i) rate[i] += sign(heat[i]);
            } else {
                for (std::int32_t i = 0; i < n; ++i) rate[(run.phase + i) >> by] += sign(heat[i]);
            }
            return;
        }
        double* acc = g.acc + run.acc;
        for (std::int32_t i = 0; i < n; ++i) {
            acc[by ? (run.phase + i) >> by : i] += ticks * sign(heat[i]);
        }
        if (run.flow >= 0) {
            double* flow = g.flow + run.flow;
            for (std::int32_t i = 0; i < n; ++i) {
                flow[by ? (run.phase + i) >> by : i] += sign(heat[i]);
            }
        }
    };
    if (run.flags & kWriteLower) {
        give(run.flags & kLowerSlow, a, low, [](double q) { return q; });
    }
    if (run.flags & kWriteUpper) {
        give(run.flags & kUpperSlow, b, high, [](double q) { return -q; });
    }
}

// All faces of the chunk whose step begins now.
void faces(const Grid& g, std::int64_t chunk) noexcept {
    for (std::int64_t level = 0; level < g.levels; ++level) {
        const std::int64_t length = std::int64_t{1} << level;
        if (g.phase % length != 0) break;
        const std::int64_t at = chunk * g.levels + level;
        std::fill(g.flow + g.flow_index[at], g.flow + g.flow_index[at + 1], 0.0);
        for (std::int64_t r = g.run_index[at]; r < g.run_index[at + 1]; ++r) {
            run_heat(g, g.runs[r], static_cast<double>(length));
        }
        for (std::int64_t f = g.outer_index[at]; f < g.outer_index[at + 1]; ++f) {
            const Outer& face = g.outer[f];
            const double q = face.area / (face.path * g.path[face.cell] + face.resistance) *
                             (face.temperature - g.temperature[face.cell]);
            g.rate[face.cell] += q;
            g.outer_rate[f] = q;
        }
    }
}

// The enthalpy of cell i of the piece as of now, `elapsed` ticks into its step.
double live_enthalpy(const Grid& g, std::int64_t number, std::int64_t i, double elapsed,
                     double tick) noexcept {
    const Piece& piece = g.pieces[number];
    double acc = 0.0;
    if (piece.acc >= 0) {
        acc = g.acc[piece.acc + i];
        for (std::int64_t level = 1; level < piece.level; ++level) {
            const std::int32_t slot = g.piece_flow[number * g.levels + level];
            const std::int64_t length = std::int64_t{1} << level, begun = g.phase % length;
            if (slot >= 0 && begun != 0) {
                acc -= static_cast<double>(length - begun) * g.flow[slot + i];
            }
        }
    }
    const std::int64_t c = piece.begin + i;
    return g.enthalpy[c] + tick / g.volume[piece.size] * (acc + elapsed * g.rate[c]);
}

struct Done {
    std::int64_t updates = 0, refreshed = 0;
    bool inside = true;
};

// The cells of the chunk whose step ends now, and what the others show to a faster neighbor.
void cells(const Grid& g, std::int64_t chunk, double tick, Done& done) noexcept {
    for (std::int64_t level = 0; level < g.levels; ++level) {
        const std::int64_t length = std::int64_t{1} << level;
        if (g.phase % length != 0) break;
        const double ticks = static_cast<double>(length);
        const std::int64_t at = chunk * g.levels + level;
        for (std::int64_t s = g.piece_index[at]; s < g.piece_index[at + 1]; ++s) {
            const Piece& piece = g.pieces[s];
            const Curves& m = g.curves[piece.material];
            const double per_volume = tick / g.volume[piece.size];
            const double lowest = m.node_enthalpy[0], highest = m.node_enthalpy[m.enthalpy_nodes - 1];
            const double slack = 1e-9 * (highest - lowest);
            double* acc = piece.acc >= 0 ? g.acc + piece.acc : nullptr;
            Places places;
            for (std::int64_t i = 0; i < piece.count; ++i) {
                const std::int64_t c = piece.begin + i;
                double heat = ticks * g.rate[c];
                if (acc) {
                    heat = acc[i] + heat;
                    acc[i] = 0.0;
                }
                const double h = g.enthalpy[c] + per_volume * heat;
                g.enthalpy[c] = h;
                g.rate[c] = 0.0;
                if (!(h >= lowest - slack && h <= highest + slack)) done.inside = false;
                show(g, piece, c, h, places);
            }
            done.updates += piece.count;
        }
        for (std::int64_t s = g.near_index[at]; s < g.near_index[at + 1]; ++s) {
            const std::int64_t number = g.near[s];
            const Piece& piece = g.pieces[number];
            const std::int64_t elapsed = g.phase % (std::int64_t{1} << piece.level);
            if (elapsed == 0) continue;
            Places places;
            for (std::int64_t i = 0; i < piece.count; ++i) {
                const double h =
                    live_enthalpy(g, number, i, static_cast<double>(elapsed), tick);
                show(g, piece, piece.begin + i, h, places);
            }
            done.refreshed += piece.count;
        }
    }
}

}  // namespace

// Starts a new cycle from the state in enthalpy and temperature.
extern "C" void local_start(Grid* grid) {
    Grid& g = *grid;
    g.phase = 0;
    const std::int64_t entries = g.chunks * g.levels;
    std::fill(g.flow, g.flow + g.flow_index[entries], 0.0);
    for (std::int64_t s = 0; s < g.piece_index[entries]; ++s) {
        const Piece& piece = g.pieces[s];
        Places places;
        for (std::int64_t i = 0; i < piece.count; ++i) {
            const std::int64_t c = piece.begin + i;
            g.path[c] = g.half_width[piece.size] /
                        conductivity_at(g.curves[piece.material], g.temperature[c],
                                        places.conduction);
            g.rate[c] = 0.0;
            if (piece.acc >= 0) g.acc[piece.acc + i] = 0.0;
        }
    }
}

// Every cell as of now, with the heat that is on its way, into arrays of the caller.
extern "C" void local_live(const Grid* grid, double tick, double* enthalpy, double* temperature) {
    const Grid& g = *grid;
    for (std::int64_t s = 0; s < g.piece_index[g.chunks * g.levels]; ++s) {
        const Piece& piece = g.pieces[s];
        const std::int64_t elapsed = g.phase % (std::int64_t{1} << piece.level);
        std::int64_t place = 0;
        for (std::int64_t i = 0; i < piece.count; ++i) {
            const std::int64_t c = piece.begin + i;
            if (elapsed == 0) {
                enthalpy[c] = g.enthalpy[c];
                temperature[c] = g.temperature[c];
                continue;
            }
            enthalpy[c] = live_enthalpy(g, s, i, static_cast<double>(elapsed), tick);
            temperature[c] = temperature_at(g.curves[piece.material], enthalpy[c], place);
        }
    }
}

// Takes `steps` steps of the caller. Returns the heat in J that entered through the outer faces, or
// NaN if an enthalpy left its curve. `seconds` gets the wall time.
extern "C" double local_advance(Grid* grid, double tick, std::int64_t steps, std::int64_t threads,
                                double* seconds) {
    Grid& g = *grid;
    const auto start = std::chrono::steady_clock::now();
    std::vector<Done> done(static_cast<std::size_t>(threads));
    std::atomic<std::int64_t> next[2];
    for (auto& n : next) n = 0;
    double total = 0.0;
    int part = 0;
    const std::int64_t cycle = std::int64_t{1} << (g.levels - 1);
    const auto complete = [&]() noexcept {
        next[part] = 0;
        if (part == 0) {
            for (std::int64_t chunk = 0; chunk < g.chunks; ++chunk) {
                double entered = 0.0;
                for (std::int64_t f = g.outer_index[chunk * g.levels];
                     f < g.outer_index[(chunk + 1) * g.levels]; ++f) {
                    entered += g.outer_rate[f];
                }
                total += entered * tick;
            }
            g.phase = (g.phase + 1) % cycle;  // 0 divides by every length, as the full cycle
        }
        part = 1 - part;
    };
    std::barrier gate(static_cast<std::ptrdiff_t>(threads), complete);
    const auto work = [&](std::int64_t thread) {
        Done mine;
        for (std::int64_t t = 0; t < steps * g.caller_ticks; ++t) {
            for (std::int64_t c; (c = next[0]++) < g.chunks;) faces(g, c);
            gate.arrive_and_wait();
            for (std::int64_t c; (c = next[1]++) < g.chunks;) cells(g, c, tick, mine);
            gate.arrive_and_wait();
        }
        done[static_cast<std::size_t>(thread)] = mine;
    };
    {
        std::vector<std::jthread> others;
        for (std::int64_t t = 1; t < threads; ++t) others.emplace_back(work, t);
        work(0);
    }
    bool inside = true;
    for (const Done& one : done) {
        g.updates += one.updates;
        g.refreshed += one.refreshed;
        inside = inside && one.inside;
    }
    *seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    return inside ? total : std::nan("");
}
