// The heavy part of tools/solid_speed/implicit_step.py, which derives the method and says what is
// conserved and what bounds the temperatures. A prototype: no checks of its inputs.
//
// One step solves, for the temperatures T of all cells at its end,
//
//     H_P(T_P) + sum of k_PN (T_P - T_N) = b_P          k_PN = weight * K_PN / V
//
// with K held constant in the step, and then takes H_new from the right-hand side in flux form.
// Every loop is over planes of constant x, and no value depends on the order of the planes: red
// cells read black ones only, and the other way round. So the bits do not depend on the threads.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <ctime>
#include <functional>
#include <limits>
#include <thread>
#include <vector>

namespace {

using std::size_t;
constexpr size_t kManyCells = 20000;  // fewer are not worth starting threads for
constexpr double kInfinity = std::numeric_limits<double>::infinity();

// One segment of an enthalpy curve: H = h + linear * s + quadratic * s^2, T = t + width * s.
struct Segment {
    double t, h, width, linear, quadratic;
};

struct Curve {
    std::vector<double> temperature, enthalpy, linear, quadratic;
    std::vector<Segment> segments;  // and a last one of zero length, the end of the curve
    std::vector<double> k_temperature, conductivity;
    double capacity = 1.0;  // smallest sensible heat capacity, turns J/m3 into K in the reports
};

struct OuterFace {
    size_t cell;
    int axis;
    double temperature, resistance;
    double conductance = 0.0;  // of the present step
};

// A sum whose error is about one rounding, however many values there are.
struct Sum {
    double total = 0.0, lost = 0.0;
    void add(double value) {
        const double next = total + value;
        lost += std::abs(total) >= std::abs(value) ? (total - next) + value : (value - next) + total;
        total = next;
    }
    [[nodiscard]] double value() const { return total + lost; }
};

// A grid of the linear correction: cells of 2, 4, 8, ... cells of the grid of the run.
struct Level {
    size_t nx = 0, ny = 0, nz = 0;
    std::vector<float> kx, ky, kz;  // to the next cell along the axis, zero at the end
    std::vector<float> outer;       // to the temperatures behind outer faces
    std::vector<float> capacity, rhs, delta;
    [[nodiscard]] size_t cells() const { return nx * ny * nz; }
};

enum Phase { kSetup, kSweep, kResidual, kCoarse, kProlong, kFinish, kLines, kPhases };

struct Settings {
    double weight_s;        // time that multiplies the heat rates at the end of the step
    double history;         // share of the last change of H added to the start
    double old_rate_s;      // time that multiplies the heat rates at the start (trapezoidal rule)
    double extrapolation;   // of the temperatures: length of this step over that of the last
    double tolerance_k;
    std::int64_t conductivity_mode;  // 0 start of the step, 1 extrapolated, 2 renewed every cycle
    std::int64_t max_cycles;
    std::int64_t coarse_sweeps;
    std::int64_t levels;
    std::int64_t plain_sweeps;  // sweeps before the first linear correction
    std::int64_t threads;
};

struct Report {
    double outer_heat_w;      // through the outer faces at the end of the step
    double old_outer_heat_w;  // at its start, for the trapezoidal rule
    double residual_k;        // largest |T(H_new) - T of the solve|
    double lowest_k, highest_k;
    double phase_s[kPhases];
    std::int64_t cycles;
    std::int64_t swept_cells;  // cells in the rows that the half sweeps of the finest grid visited
};

class Solver {
public:
    size_t nx, ny, nz, plane, cells;
    std::vector<std::uint8_t> ids;
    double volume, area[3], half[3];
    std::vector<Curve> curves;
    std::vector<float> contact_f;  // m2 K/W, by 256 * ID + ID of the two cells
    std::vector<OuterFace> outer;
    std::vector<size_t> row_first_outer;  // index into `outer` of the first face of each row
    double low_k, high_k;
    std::vector<float> kx, ky, kz;  // W/K / V * weight, to the next cell along the axis
    std::vector<Level> coarse;
    // By color and row of cells along z: the largest change in K in the last half sweep, and a
    // bound of the residual that the changes next door have left since the row was solved.
    std::vector<double> moved[2], pending[2];
    // Largest stiffness (sum of K over the capacity) in a row. A cell whose neighbors have moved by
    // at most d has a residual of at most d times ITS stiffness, not theirs.
    std::vector<double> stiffest[2];
    std::vector<float> zero_k;
    std::vector<double> zero_t;
    int threads = 1;

    // Processor time of the process with one thread, which other programs on the machine disturb
    // little; the time on the clock with more.
    [[nodiscard]] double seconds() const {
        if (threads == 1) return static_cast<double>(std::clock()) / CLOCKS_PER_SEC;
        const auto now = std::chrono::steady_clock::now().time_since_epoch();
        return std::chrono::duration<double>(now).count();
    }

    template <class F>
    void planes(size_t count, const F& work, size_t cells_in_all = kManyCells) {
        const size_t used = cells_in_all < kManyCells ? 1 : std::min<size_t>(static_cast<size_t>(threads), count);
        if (used <= 1) {
            work(size_t{0}, count, size_t{0});
            return;
        }
        std::vector<std::thread> pool;
        for (size_t t = 1; t < used; ++t) {
            pool.emplace_back([&, t] { work(count * t / used, count * (t + 1) / used, t); });
        }
        work(size_t{0}, count / used, size_t{0});
        for (auto& thread : pool) thread.join();
    }

    static double conductivity(const Curve& c, double at) {
        const auto& t = c.k_temperature;
        if (at <= t.front()) return c.conductivity.front();
        if (at >= t.back()) return c.conductivity.back();
        size_t i = 0;
        while (at >= t[i + 1]) ++i;
        return c.conductivity[i] +
               (c.conductivity[i + 1] - c.conductivity[i]) * ((at - t[i]) / (t[i + 1] - t[i]));
    }

    // The temperature T with H(T) + g * T = target: the exact root on the segment of the curve
    // that holds it, a plateau included. g = 0 gives T(H). Beyond the ends: the end.
    static double solve_cell(const Curve& c, double g, double target) {
        const Segment* segment = c.segments.data();
        const Segment* last = segment + c.segments.size() - 1;
        if (target <= segment->h + g * segment->t) return segment->t;
        while (segment < last && target >= segment[1].h + g * segment[1].t) ++segment;
        if (segment == last) return last->t;
        const double rise = target - (segment->h + g * segment->t);
        const double slope = segment->linear + g * segment->width;
        const double root = std::sqrt(std::max(slope * slope + 4.0 * segment->quadratic * rise, 0.0));
        return segment->t + segment->width * std::min(2.0 * rise / (slope + root), 1.0);
    }

    // The enthalpies that belong to a temperature, from `low` to `high` (equal but on a plateau),
    // and the slope dH/dT, infinite on a plateau.
    static void enthalpy_at(const Curve& c, double at, double& low, double& high, double& slope) {
        const auto& t = c.temperature;
        const size_t last = t.size() - 1;
        size_t i = 0;
        while (i + 1 < last && at > t[i + 1]) ++i;
        // Here t[i] < at <= t[i + 1] (or the first segment). A plateau begins where at == t[i + 1].
        if (i + 2 <= last && at == t[i + 1] && t[i + 2] == t[i + 1]) {
            low = c.enthalpy[i + 1];
            high = c.enthalpy[i + 2];
            slope = kInfinity;
            return;
        }
        const double width = t[i + 1] - t[i];
        const double s = (at - t[i]) / width;
        low = high = c.enthalpy[i] + s * (c.linear[i] + c.quadratic[i] * s);
        slope = (c.linear[i] + 2.0 * c.quadratic[i] * s) / width;
    }

    // Conductances with the conductivities at `at`, times `factor`; the outer faces too.
    void conductances(const double* at, double factor) {
        const float scale[3] = {static_cast<float>(area[0] * factor), static_cast<float>(area[1] * factor),
                                static_cast<float>(area[2] * factor)};
        const float width[3] = {static_cast<float>(half[0]), static_cast<float>(half[1]),
                                static_cast<float>(half[2])};
        planes(nx, [&](size_t begin, size_t end, size_t) {
            std::vector<float> here(plane), next(plane), touch(nz);
            const auto resistivity = [&](size_t x, std::vector<float>& out) {
                const std::uint8_t* id = &ids[x * plane];
                const double* t = at + x * plane;
                for (size_t i = 0; i < plane; ++i)
                    out[i] = id[i] ? static_cast<float>(conductivity(curves[id[i]], t[i])) : 1.0F;
                for (size_t i = 0; i < plane; ++i) out[i] = 1.0F / out[i];
            };
            // The conductances from a row of cells to the row `stride` cells on.
            const auto row = [&](const std::uint8_t* id, size_t stride, const float* one,
                                 const float* other, int a, size_t n, float* k) {
                for (size_t z = 0; z < n; ++z)
                    touch[z] = contact_f[(static_cast<size_t>(id[z]) << 8U) | id[z + stride]];
                const float w = width[a], f = scale[a];
                for (size_t z = 0; z < n; ++z) k[z] = f / (w * (one[z] + other[z]) + touch[z]);
            };
            resistivity(begin, next);
            for (size_t x = begin; x < end; ++x) {
                std::swap(here, next);
                if (x + 1 < nx) resistivity(x + 1, next);
                for (size_t y = 0; y < ny; ++y) {
                    const size_t i = y * nz, c = x * plane + i;
                    const std::uint8_t* id = &ids[c];
                    if (x + 1 < nx) row(id, plane, &here[i], &next[i], 0, nz, &kx[c]);
                    if (y + 1 < ny) row(id, nz, &here[i], &here[i + nz], 1, nz, &ky[c]);
                    row(id, 1, &here[i], &here[i + 1], 2, nz - 1, &kz[c]);
                }
            }
        });
        for (OuterFace& face : outer) {
            const double k = conductivity(curves[ids[face.cell]], at[face.cell]);
            const int a = face.axis;
            face.conductance = area[a] * factor / (half[a] / k + face.resistance);
        }
    }

    struct Row {
        const float *x_low, *x_high, *y_low, *y_high, *z_high;
        const double *t, *tx_low, *tx_high, *ty_low, *ty_high;
        // The sum of the conductances of cell z, and that of conductance times neighbor.
        void gather(size_t z, size_t nz, double& sum, double& in) const {
            const double a = x_low[z], b = x_high[z], c = y_low[z], d = y_high[z], f = z_high[z];
            const double e = z ? z_high[static_cast<std::ptrdiff_t>(z) - 1] : 0.0;
            sum = a + b + c + d + e + f;
            in = a * tx_low[z] + b * tx_high[z] + c * ty_low[z] + d * ty_high[z] +
                 (z ? e * t[static_cast<std::ptrdiff_t>(z) - 1] : 0.0) +
                 (z + 1 < nz ? f * t[z + 1] : 0.0);
        }
    };

    Row row_at(const double* t, size_t x, size_t y) const {
        const size_t c = x * plane + y * nz;
        return {x ? &kx[c - plane] : zero_k.data(), &kx[c],
                y ? &ky[c - nz] : zero_k.data(),    &ky[c],
                &kz[c],                             t + c,
                x ? t + c - plane : zero_t.data(),  x + 1 < nx ? t + c + plane : zero_t.data(),
                y ? t + c - nz : zero_t.data(),     y + 1 < ny ? t + c + nz : zero_t.data()};
    }

    void add_outer(size_t cell, size_t& face, double& sum, double& in) const {
        while (face < outer.size() && outer[face].cell < cell) ++face;
        for (size_t f = face; f < outer.size() && outer[f].cell == cell; ++f) {
            sum += outer[f].conductance;
            in += outer[f].conductance * outer[f].temperature;
        }
    }

    // The largest change of the cells of one color in the last half sweep, in the row and in the
    // four rows beside it: all the neighbors of the cells of the other color in this row.
    double near(int color, size_t x, size_t y) const {
        const std::vector<double>& other = moved[color];
        const size_t r = x * ny + y;
        double most = other[r];
        if (x) most = std::max(most, other[r - ny]);
        if (x + 1 < nx) most = std::max(most, other[r + ny]);
        if (y) most = std::max(most, other[r - 1]);
        if (y + 1 < ny) most = std::max(most, other[r + 1]);
        return most;
    }

    // The largest residual, over the sensible capacity, that the last half sweep, of the black
    // cells, has left in red ones; where a bound for the row is below the tolerance, that bound. A
    // row of sand and copper needs the residual itself: sand moves far and copper is stiff.
    double left_in_red(const double* b, const double* t, double tolerance_k) {
        std::vector<double> largest(static_cast<size_t>(threads), 0.0);
        planes(nx, [&](size_t begin, size_t end, size_t thread) {
            double worst = 0.0;
            for (size_t x = begin; x < end; ++x)
                for (size_t y = 0; y < ny; ++y) {
                    const size_t r = x * ny + y;
                    const double bound = near(1, x, y) * stiffest[0][r];
                    if (bound <= tolerance_k) {
                        worst = std::max(worst, bound);
                        continue;
                    }
                    const size_t first = r * nz;
                    const Row row = row_at(t, x, y);
                    size_t face = row_first_outer[r];
                    const size_t face_end = row_first_outer[r + 1];
                    for (size_t z = (x + y) & 1U; z < nz; z += 2) {
                        const size_t c = first + z;
                        if (!ids[c]) continue;
                        double sum, in, low, high, slope;
                        row.gather(z, nz, sum, in);
                        if (face < face_end) add_outer(c, face, sum, in);
                        const Curve& curve = curves[ids[c]];
                        enthalpy_at(curve, t[c], low, high, slope);
                        const double wanted = b[c] + in - sum * t[c];
                        const double off = std::abs(wanted - std::clamp(wanted, low, high));
                        worst = std::max(worst, off / curve.capacity);
                    }
                }
            largest[thread] = worst;
        });
        return *std::max_element(largest.begin(), largest.end());
    }

    // One nonlinear Gauss-Seidel sweep over the cells of one color.
    // A row whose neighbors have hardly moved since its last visit is left out.
    void sweep(int color, const double* b, double* t, double tolerance_k, std::int64_t& visited) {
        std::vector<std::int64_t> count(static_cast<size_t>(threads), 0);
        planes(nx, [&](size_t begin, size_t end, size_t thread) {
            for (size_t x = begin; x < end; ++x) {
                for (size_t y = 0; y < ny; ++y) {
                    const size_t r = x * ny + y;
                    double& waits = pending[color][r];
                    waits += near(1 - color, x, y) * stiffest[color][r];
                    double& most = moved[color][r];
                    most = 0.0;
                    if (waits <= 0.25 * tolerance_k) continue;
                    waits = 0.0;
                    double stiff = 0.0;
                    count[thread] += static_cast<std::int64_t>(nz);
                    const size_t first = x * plane + y * nz;
                    const Row row = row_at(t, x, y);
                    size_t face = row_first_outer[x * ny + y];
                    const size_t face_end = row_first_outer[x * ny + y + 1];
                    for (size_t z = (x + y + static_cast<size_t>(color)) & 1U; z < nz; z += 2) {
                        const size_t c = first + z;
                        if (!ids[c]) continue;
                        double sum, in;
                        row.gather(z, nz, sum, in);
                        if (face < face_end) add_outer(c, face, sum, in);
                        const Curve& curve = curves[ids[c]];
                        const double now = solve_cell(curve, sum, b[c] + in);
                        most = std::max(most, std::abs(now - t[c]));
                        stiff = std::max(stiff, sum / curve.capacity);
                        t[c] = now;
                    }
                    stiffest[color][r] = stiff;
                }
            }
        });
        for (const std::int64_t cells_seen : count) visited += cells_seen;
    }

    // Residual and capacity of the cells, summed over the cells of the first coarse grid.
    void restrict_residual(const double* b, const double* t) {
        Level& level = coarse[0];
        planes(level.nx, [&](size_t begin, size_t end, size_t) {
            std::vector<double> rhs(level.ny * level.nz), capacity(level.ny * level.nz);
            for (size_t cx = begin; cx < end; ++cx) {
                std::fill(rhs.begin(), rhs.end(), 0.0);
                std::fill(capacity.begin(), capacity.end(), 0.0);
                for (size_t x = 2 * cx; x < std::min(2 * cx + 2, nx); ++x) {
                    for (size_t y = 0; y < ny; ++y) {
                        const size_t first = x * plane + y * nz;
                        const Row row = row_at(t, x, y);
                        size_t face = row_first_outer[x * ny + y];
                        const size_t face_end = row_first_outer[x * ny + y + 1];
                        const size_t to = (y / 2) * level.nz;
                        for (size_t z = 0; z < nz; ++z) {
                            const size_t c = first + z;
                            if (!ids[c]) continue;
                            double low, high, slope;
                            enthalpy_at(curves[ids[c]], t[c], low, high, slope);
                            capacity[to + z / 2] += slope;
                            if (((x + y + z) & 1U) != 0) continue;  // swept last: no residual
                            double sum, in;
                            row.gather(z, nz, sum, in);
                            if (face < face_end) add_outer(c, face, sum, in);
                            const double wanted = b[c] + in - sum * t[c];
                            rhs[to + z / 2] += wanted - std::clamp(wanted, low, high);
                        }
                    }
                }
                const size_t first = cx * level.ny * level.nz;
                for (size_t i = 0; i < rhs.size(); ++i) {
                    level.rhs[first + i] = static_cast<float>(rhs[i]);
                    level.capacity[first + i] =
                        static_cast<float>(capacity[i] > 0.0 ? std::min(capacity[i], 1e30) : 1.0);
                }
            }
        });
    }

    // Conductances of a coarse grid: through each pair of fine cells at the common face, the heat
    // passes half of the fine link behind it, the link across the face and half of the one beyond.
    // Not less than half of the link itself: a correction that is constant in each coarse cell
    // would need the whole of it (Galerkin), and with less than half of that it can overshoot by
    // more than it corrects, as it did where a thin layer of sand lay behind copper.
    void coarsen(const float* fine[3], size_t fx, size_t fy, size_t fz, Level& level) {
        const size_t n[3] = {fx, fy, fz};
        const size_t stride[3] = {fy * fz, fz, 1};
        float* to[3] = {level.kx.data(), level.ky.data(), level.kz.data()};
        const size_t cn[3] = {level.nx, level.ny, level.nz};
        planes(level.nx, [&](size_t begin, size_t end, size_t) {
            for (size_t cx = begin; cx < end; ++cx)
                for (size_t cy = 0; cy < cn[1]; ++cy)
                    for (size_t cz = 0; cz < cn[2]; ++cz) {
                        const size_t at[3] = {cx, cy, cz};
                        const size_t cc = (cx * cn[1] + cy) * cn[2] + cz;
                        for (int a = 0; a < 3; ++a) {
                            double total = 0.0;
                            if (at[a] + 1 < cn[a]) {
                                const int u = (a + 1) % 3, v = (a + 2) % 3;
                                const size_t base = (2 * at[a] + 1) * stride[a];
                                for (size_t i = 2 * at[u]; i < std::min(2 * at[u] + 2, n[u]); ++i)
                                    for (size_t j = 2 * at[v]; j < std::min(2 * at[v] + 2, n[v]); ++j) {
                                        const size_t f = base + i * stride[u] + j * stride[v];
                                        const double across = fine[a][f];
                                        if (across <= 0.0) continue;
                                        const double behind = fine[a][f - stride[a]];
                                        const double beyond = fine[a][f + stride[a]];
                                        double r = 1.0 / across;
                                        if (behind > 0.0) r += 0.5 / behind;
                                        if (beyond > 0.0) r += 0.5 / beyond;
                                        total += std::max(1.0 / r, 0.5 * across);
                                    }
                            }
                            to[a][cc] = static_cast<float>(total);
                        }
                    }
        }, level.cells());
    }

    void build_coarse(size_t count) {
        coarse.resize(count);
        size_t n[3] = {nx, ny, nz};
        const float* fine[3] = {kx.data(), ky.data(), kz.data()};
        for (Level& level : coarse) {
            const size_t fx = n[0], fy = n[1], fz = n[2];
            for (size_t& m : n) m = (m + 1) / 2;
            level.nx = n[0], level.ny = n[1], level.nz = n[2];
            for (auto* v : {&level.kx, &level.ky, &level.kz, &level.outer, &level.capacity,
                            &level.rhs, &level.delta})
                v->resize(level.cells());
            coarsen(fine, fx, fy, fz, level);
            fine[0] = level.kx.data(), fine[1] = level.ky.data(), fine[2] = level.kz.data();
        }
        for (size_t l = 0; l < coarse.size(); ++l) {
            Level& level = coarse[l];
            std::fill(level.outer.begin(), level.outer.end(), 0.0F);
            for (const OuterFace& face : outer) {
                const size_t x = face.cell / plane, y = face.cell % plane / nz, z = face.cell % nz;
                const size_t s = l + 1;
                level.outer[((x >> s) * level.ny + (y >> s)) * level.nz + (z >> s)] +=
                    static_cast<float>(face.conductance);
            }
        }
    }

    // One pass over a coarse grid: solves the cells of `color`, or adds the residual of all cells
    // to the right-hand side of the next grid when `next` is given.
    void coarse_pass(Level& g, int color, Level* next) {
        const size_t cp = g.ny * g.nz;
        planes(next ? next->nx : g.nx, [&](size_t begin, size_t end, size_t) {
            const size_t from = next ? 2 * begin : begin;
            const size_t to = next ? std::min(2 * end, g.nx) : end;
            for (size_t x = from; x < to; ++x)
                for (size_t y = 0; y < g.ny; ++y) {
                    const size_t step = next ? 1 : 2;
                    for (size_t z = next ? 0 : (x + y + static_cast<size_t>(color)) & 1U; z < g.nz; z += step) {
                        const size_t c = (x * g.ny + y) * g.nz + z;
                        const float* d = g.delta.data();
                        float sum = g.capacity[c] + g.outer[c], in = g.rhs[c];
                        const auto link = [&](bool there, float k, size_t n) {
                            if (there) sum += k, in += k * d[n];
                        };
                        link(x > 0, x ? g.kx[c - cp] : 0.0F, c - cp);
                        link(x + 1 < g.nx, g.kx[c], c + cp);
                        link(y > 0, y ? g.ky[c - g.nz] : 0.0F, c - g.nz);
                        link(y + 1 < g.ny, g.ky[c], c + g.nz);
                        link(z > 0, z ? g.kz[c - 1] : 0.0F, c - 1);
                        link(z + 1 < g.nz, g.kz[c], c + 1);
                        if (next) {
                            const size_t cc = ((x / 2) * next->ny + y / 2) * next->nz + z / 2;
                            next->rhs[cc] += in - sum * d[c];
                            next->capacity[cc] = std::min(next->capacity[cc] + g.capacity[c], 1e30F);
                        } else {
                            g.delta[c] = in / sum;
                        }
                    }
                }
        }, g.cells());
    }

    void coarse_cycle(size_t l, int sweeps) {
        Level& g = coarse[l];
        std::fill(g.delta.begin(), g.delta.end(), 0.0F);
        const bool last = l + 1 == coarse.size();
        for (int i = 0; i < (last ? 4 * sweeps : sweeps); ++i) {
            coarse_pass(g, 0, nullptr);
            coarse_pass(g, 1, nullptr);
        }
        if (last) return;
        Level& next = coarse[l + 1];
        std::fill(next.rhs.begin(), next.rhs.end(), 0.0F);
        std::fill(next.capacity.begin(), next.capacity.end(), 0.0F);
        coarse_pass(g, 0, &next);
        coarse_cycle(l + 1, sweeps);
        planes(g.nx, [&](size_t begin, size_t end, size_t) {
            for (size_t x = begin; x < end; ++x)
                for (size_t y = 0; y < g.ny; ++y)
                    for (size_t z = 0; z < g.nz; ++z)
                        g.delta[(x * g.ny + y) * g.nz + z] +=
                            next.delta[((x / 2) * next.ny + y / 2) * next.nz + z / 2];
        }, g.cells());
        for (int i = 0; i < sweeps; ++i) {
            coarse_pass(g, 1, nullptr);
            coarse_pass(g, 0, nullptr);
        }
    }

    void add_correction(double* t) {
        const Level& g = coarse[0];
        planes(nx, [&](size_t begin, size_t end, size_t) {
            for (size_t x = begin; x < end; ++x)
                for (size_t y = 0; y < ny; ++y) {
                    const float* delta = &g.delta[((x / 2) * g.ny + y / 2) * g.nz];
                    double* row = t + x * plane + y * nz;
                    double most = 0.0;
                    // Only the black cells: the next half sweep replaces the red ones.
                    // And no further than the ends of the segment of the curve that holds the
                    // cell: beyond them the slope that the correction was found with is wrong.
                    const std::uint8_t* id = &ids[x * plane + y * nz];
                    for (size_t z = (x + y + 1) & 1U; z < nz; z += 2) {
                        if (!id[z]) continue;
                        const auto& nodes = curves[id[z]].temperature;
                        size_t i = 0;
                        while (i + 2 < nodes.size() && row[z] > nodes[i + 1]) ++i;
                        const double before = row[z];
                        row[z] = std::clamp(before + static_cast<double>(delta[z / 2]),
                                            std::max(nodes[i], low_k), std::min(nodes[i + 1], high_k));
                        most = std::max(most, std::abs(row[z] - before));
                    }
                    // Added to what the black cells moved in the sweep, and they are to be solved
                    // again themselves: they are off by the correction, also where nothing is stiff.
                    moved[1][x * ny + y] += most;
                    pending[1][x * ny + y] += most * (1.0 + stiffest[1][x * ny + y]);
                }
        });
    }

    // H_new = b + heat through the faces, and T(H_new). `t` holds the solution of the solve and
    // is replaced plane by plane, so each thread keeps copies of the planes it still needs.
    void finish(const double* b, double* h, double* t, Report& report) {
        const size_t used = std::min<size_t>(static_cast<size_t>(threads), nx);
        std::vector<Report> part(static_cast<size_t>(threads), Report{0, 0, 0, kInfinity, -kInfinity, {}, 0, 0});
        std::vector<double> edge(plane * (used + 1));  // first plane of each thread, before it changes
        for (size_t i = 0; i < used; ++i) std::copy_n(t + nx * i / used * plane, plane, &edge[i * plane]);
        std::vector<double> below(plane * used);  // last plane before each thread
        for (size_t i = 1; i < used; ++i)
            std::copy_n(t + (nx * i / used - 1) * plane, plane, &below[i * plane]);
        std::vector<double> plane_heat(nx, 0.0);
        planes(nx, [&](size_t begin, size_t end, size_t thread) {
            std::vector<double> low(plane), here(plane);
            if (begin > 0) std::copy_n(&below[thread * plane], plane, low.data());
            Report& mine = part[thread];
            for (size_t x = begin; x < end; ++x) {
                std::copy_n(t + x * plane, plane, here.data());
                const double* above = x + 1 < end ? t + (x + 1) * plane : &edge[(thread + 1) * plane];
                Sum heat;
                for (size_t y = 0; y < ny; ++y) {
                    const size_t first = x * plane + y * nz;
                    Row row = row_at(t, x, y);
                    row.t = &here[y * nz];
                    row.tx_low = x ? &low[y * nz] : zero_t.data();
                    row.tx_high = x + 1 < nx ? above + y * nz : zero_t.data();
                    row.ty_low = y ? row.t - nz : zero_t.data();
                    row.ty_high = y + 1 < ny ? row.t + nz : zero_t.data();
                    size_t face = row_first_outer[x * ny + y];
                    const size_t face_end = row_first_outer[x * ny + y + 1];
                    for (size_t z = 0; z < nz; ++z) {
                        const size_t c = first + z;
                        if (!ids[c]) continue;
                        const double at = row.t[z];
                        double rate = row.x_low[z] * (row.tx_low[z] - at);
                        rate += row.x_high[z] * (row.tx_high[z] - at);
                        rate += row.y_low[z] * (row.ty_low[z] - at);
                        rate += row.y_high[z] * (row.ty_high[z] - at);
                        if (z) rate += kz[c - 1] * (row.t[z - 1] - at);
                        if (z + 1 < nz) rate += kz[c] * (row.t[z + 1] - at);
                        for (; face < face_end && outer[face].cell <= c; ++face) {
                            const double through = outer[face].conductance * (outer[face].temperature - at);
                            rate += through;
                            heat.add(through);
                        }
                        h[c] = b[c] + rate;
                        if (mine.cycles >= 0) {
                            const double now = solve_cell(curves[ids[c]], 0.0, h[c]);
                            mine.residual_k = std::max(mine.residual_k, std::abs(now - at));
                            // The curve may end at the bounds: beyond it, go on in the report.
                            const Curve& curve = curves[ids[c]];
                            const double beyond = h[c] - std::clamp(h[c], curve.enthalpy.front(), curve.enthalpy.back());
                            mine.lowest_k = std::min(mine.lowest_k, now + beyond / curve.capacity);
                            mine.highest_k = std::max(mine.highest_k, now + beyond / curve.capacity);
                            t[c] = now;
                        }
                    }
                }
                plane_heat[x] = heat.value();
                std::swap(low, here);
            }
        });
        Sum heat;
        for (const double value : plane_heat) heat.add(value);
        report.outer_heat_w = heat.value();
        report.lowest_k = kInfinity, report.highest_k = -kInfinity;
        for (const Report& p : part) {
            report.residual_k = std::max(report.residual_k, p.residual_k);
            report.lowest_k = std::min(report.lowest_k, p.lowest_k);
            report.highest_k = std::max(report.highest_k, p.highest_k);
        }
    }

    void advance(const double* h_old, const double* t_old, double* h_new, double* t_new,
                 const Settings& set, Report& report) {
        threads = static_cast<int>(set.threads);
        report = {};
        double since = seconds();
        const auto lap = [&](Phase phase) {
            const double now = seconds();
            report.phase_s[phase] += now - since;
            since = now;
        };
        // On entry h_new and t_new hold the state before the last step (or anything, when
        // history and extrapolation are zero). From here on h_new is b and t_new the iterate.
        if (set.old_rate_s > 0.0) {
            conductances(t_old, set.old_rate_s / volume);
            std::copy_n(t_old, cells, t_new);
            finish(h_old, h_new, t_new, report);
            report.old_outer_heat_w = report.outer_heat_w / (set.old_rate_s / volume);
            std::copy_n(t_old, cells, t_new);
        } else {
            planes(nx, [&](size_t begin, size_t end, size_t) {
                for (size_t c = begin * plane; c < end * plane; ++c) {
                    if (!ids[c]) {
                        h_new[c] = 0.0, t_new[c] = 0.0;
                        continue;
                    }
                    h_new[c] = set.history == 0.0 ? h_old[c] : h_old[c] + set.history * (h_old[c] - h_new[c]);
                    t_new[c] = set.extrapolation == 0.0 ? t_old[c]
                        : std::clamp(t_old[c] + set.extrapolation * (t_old[c] - t_new[c]), low_k, high_k);
                }
            });
        }
        const double factor = set.weight_s / volume;
        conductances(set.conductivity_mode == 0 ? t_old : t_new, factor);
        const size_t count = static_cast<size_t>(set.levels);
        bool built = false;
        lap(kSetup);
        const auto all_rows = [&] {
            for (int color = 0; color < 2; ++color) {
                moved[color].assign(nx * ny, 0.0);
                pending[color].assign(nx * ny, kInfinity);
                stiffest[color].assign(nx * ny, 0.0);
            }
        };
        all_rows();
        double before = kInfinity;
        for (;;) {
            sweep(0, h_new, t_new, set.tolerance_k, report.swept_cells);
            sweep(1, h_new, t_new, set.tolerance_k, report.swept_cells);
            const double left = left_in_red(h_new, t_new, set.tolerance_k);
            ++report.cycles;
            lap(kSweep);
            if (left <= set.tolerance_k || report.cycles >= set.max_cycles) break;
            if (set.conductivity_mode == 2) {
                conductances(t_new, factor);
                built = false;
                all_rows();
                lap(kSetup);
            }
            // Where cells pass corners of their curves, the linear correction can undo what the
            // sweeps gain. The sweeps alone always converge, so a cycle without it follows.
            const bool stalled = left > 0.8 * before;
            before = stalled ? kInfinity : left;
            if (!count || stalled || report.cycles <= set.plain_sweeps) continue;
            if (!built) build_coarse(count);
            built = true;
            lap(kSetup);
            restrict_residual(h_new, t_new);
            lap(kResidual);
            coarse_cycle(0, static_cast<int>(set.coarse_sweeps));
            lap(kCoarse);
            add_correction(t_new);
            lap(kProlong);
        }
        finish(h_new, h_new, t_new, report);
        report.outer_heat_w /= factor;
        lap(kFinish);
    }

    // --- one-dimensional steps along the lines of one axis -------------------------------------

    // Solves H + (line operator) T = b on one line by Newton's method and ends in flux form.
    // Returns the number of iterations.
    struct Line {
        std::vector<double> b, k, t, h, slope, up, rhs, ambient, ambient_k;
        std::vector<const Curve*> curve;
        explicit Line(size_t n) : b(n), k(n), t(n), h(n), slope(n), up(n), rhs(n), ambient(n), ambient_k(n), curve(n) {}
    };

    static double rate(const Line& l, size_t n, size_t i) {
        double q = l.ambient_k[i] - l.ambient[i] * l.t[i];
        if (i) q += l.k[i - 1] * (l.t[i - 1] - l.t[i]);
        if (i + 1 < n) q += l.k[i] * (l.t[i + 1] - l.t[i]);
        return q;
    }

    // dT/dH at H.
    static double inverse_slope(const Curve& c, double h) {
        const size_t last = c.enthalpy.size() - 1;
        size_t i = 0;
        while (i + 1 < last && h >= c.enthalpy[i + 1]) ++i;
        const double width = c.temperature[i + 1] - c.temperature[i];
        if (width == 0.0) return 0.0;
        const double r = (h - c.enthalpy[i]) / c.linear[i], q = c.quadratic[i] / c.linear[i];
        return width / (c.linear[i] * std::sqrt(std::max(1.0 + 4.0 * q * r, 1e-6)));
    }

    std::int64_t solve_line(Line& l, size_t n, double tolerance_k, std::int64_t limit) const {
        std::int64_t count = 0;
        for (size_t i = 0; i < n; ++i) l.h[i] = l.b[i];
        for (size_t i = 0; i < n; ++i) l.t[i] = l.curve[i] ? solve_cell(*l.curve[i], 0.0, l.h[i]) : 0.0;
        for (;; ++count) {
            double worst = 0.0;
            for (size_t i = 0; i < n; ++i) {
                if (!l.curve[i]) { l.rhs[i] = 0.0; l.slope[i] = 0.0; continue; }
                l.rhs[i] = l.b[i] + rate(l, n, i) - l.h[i];
                worst = std::max(worst, std::abs(l.rhs[i]) / l.curve[i]->capacity);
                l.slope[i] = inverse_slope(*l.curve[i], l.h[i]);
            }
            if (worst <= tolerance_k || count >= limit) break;
            // (1 + s_i d_i) x_i - k_(i-1) d_(i-1) x_(i-1) - k_i d_(i+1) x_(i+1) = rhs_i
            double before = 0.0;
            for (size_t i = 0; i < n; ++i) {
                const double below = i ? l.k[i - 1] : 0.0, above = i + 1 < n ? l.k[i] : 0.0;
                double diagonal = 1.0 + (below + above + l.ambient[i]) * l.slope[i];
                double r = l.rhs[i];
                if (i) {
                    const double lower = below * l.slope[i - 1];
                    diagonal -= lower * l.up[i - 1];
                    r += lower * before;
                }
                l.up[i] = i + 1 < n ? above * l.slope[i + 1] / diagonal : 0.0;
                before = l.rhs[i] = r / diagonal;
            }
            for (size_t i = n - 1; i-- > 0;) l.rhs[i] += l.up[i] * l.rhs[i + 1];
            for (size_t i = 0; i < n; ++i) {
                if (!l.curve[i]) continue;
                l.h[i] += l.rhs[i];
                l.t[i] = solve_cell(*l.curve[i], 0.0, l.h[i]);
            }
            // Newton can jump back and forth across a corner of the curve; a sweep of exact
            // solves of single cells breaks that.
            if (count >= 3) {
                for (size_t i = 0; i < n; ++i) {
                    if (!l.curve[i]) continue;
                    const double sum = (i ? l.k[i - 1] : 0.0) + (i + 1 < n ? l.k[i] : 0.0) + l.ambient[i];
                    const double in = rate(l, n, i) + sum * l.t[i];
                    l.t[i] = solve_cell(*l.curve[i], sum, l.b[i] + in);
                    l.h[i] = l.b[i] + in - sum * l.t[i];
                }
            }
        }
        // Flux form: what leaves one cell enters the next, whatever the tolerance.
        for (size_t i = 0; i < n; ++i) l.h[i] = l.b[i] + (l.curve[i] ? rate(l, n, i) : 0.0);
        return count;
    }

    // Three (order 0 or 1: x y z or z y x) one-dimensional implicit steps of the full length.
    void advance_lines(const double* h_old, const double* t_old, double* h_new, double* t_new,
                       const Settings& set, std::int64_t order, Report& report) {
        report = {};
        threads = static_cast<int>(set.threads);
        const double start = seconds();
        conductances(t_old, set.weight_s / volume);
        for (size_t c = 0; c < cells; ++c) h_new[c] = ids[c] ? h_old[c] : 0.0;
        std::vector<std::vector<size_t>> faces_of(3);
        const size_t n[3] = {nx, ny, nz}, stride[3] = {plane, nz, 1};
        const std::vector<float>* k[3] = {&kx, &ky, &kz};
        Sum heat;
        std::vector<double> ambient(outer.empty() ? 0 : cells), ambient_k(ambient.size());
        for (int i = 0; i < 3; ++i) {
            const int a = order == 0 ? i : 2 - i;
            std::fill(ambient.begin(), ambient.end(), 0.0);
            std::fill(ambient_k.begin(), ambient_k.end(), 0.0);
            for (const OuterFace& f : outer)
                if (f.axis == a) ambient[f.cell] += f.conductance, ambient_k[f.cell] += f.conductance * f.temperature;
            const int u = a == 0 ? 1 : 0, v = a == 2 ? 1 : 2;
            Line line(n[a]);
            for (size_t p = 0; p < n[u]; ++p)
                for (size_t q = 0; q < n[v]; ++q) {
                    const size_t first = p * stride[u] + q * stride[v];
                    for (size_t j = 0; j < n[a]; ++j) {
                        const size_t c = first + j * stride[a];
                        line.b[j] = h_new[c];
                        line.k[j] = (*k[a])[c];
                        line.curve[j] = ids[c] ? &curves[ids[c]] : nullptr;
                        line.ambient[j] = ambient.empty() ? 0.0 : ambient[c];
                        line.ambient_k[j] = ambient.empty() ? 0.0 : ambient_k[c];
                    }
                    report.cycles += solve_line(line, n[a], set.tolerance_k, set.max_cycles);
                    for (size_t j = 0; j < n[a]; ++j) {
                        const size_t c = first + j * stride[a];
                        h_new[c] = line.h[j];
                        if (line.ambient[j] > 0.0) heat.add(line.ambient_k[j] - line.ambient[j] * line.t[j]);
                    }
                }
        }
        report.lowest_k = kInfinity, report.highest_k = -kInfinity;
        for (size_t c = 0; c < cells; ++c) {
            t_new[c] = ids[c] ? solve_cell(curves[ids[c]], 0.0, h_new[c]) : 0.0;
            if (ids[c]) report.lowest_k = std::min(report.lowest_k, t_new[c]), report.highest_k = std::max(report.highest_k, t_new[c]);
        }
        report.outer_heat_w = heat.value() / (set.weight_s / volume);
        report.phase_s[kLines] = seconds() - start;
    }
};

}  // namespace

extern "C" {

void* make_solver(const std::int64_t* shape, const double* spacing, const std::uint8_t* ids,
                  const double* contact, std::int64_t contact_size, double low_k, double high_k) {
    auto* s = new Solver;
    s->nx = static_cast<size_t>(shape[0]), s->ny = static_cast<size_t>(shape[1]);
    s->nz = static_cast<size_t>(shape[2]);
    s->plane = s->ny * s->nz, s->cells = s->nx * s->plane;
    s->ids.assign(ids, ids + s->cells);
    s->volume = spacing[0] * spacing[1] * spacing[2];
    for (int a = 0; a < 3; ++a) s->area[a] = s->volume / spacing[a], s->half[a] = spacing[a] / 2.0;
    s->contact_f.assign(256 * 256, std::numeric_limits<float>::infinity());
    for (std::int64_t i = 0; i < contact_size; ++i)
        for (std::int64_t j = 0; j < contact_size; ++j)
            s->contact_f[static_cast<size_t>(256 * i + j)] = static_cast<float>(contact[i * contact_size + j]);
    s->curves.resize(256);
    s->low_k = low_k, s->high_k = high_k;
    s->kx.resize(s->cells), s->ky.resize(s->cells), s->kz.resize(s->cells);
    s->zero_k.assign(s->plane, 0.0F), s->zero_t.assign(s->plane, 0.0);
    s->row_first_outer.assign(s->nx * s->ny + 1, 0);
    return s;
}

void add_material(void* solver, std::int64_t id, std::int64_t nodes, const double* temperature,
                  const double* enthalpy, const double* linear, const double* quadratic,
                  std::int64_t points, const double* k_temperature, const double* conductivity,
                  double capacity) {
    Curve& c = static_cast<Solver*>(solver)->curves[static_cast<size_t>(id)];
    c.temperature.assign(temperature, temperature + nodes);
    c.enthalpy.assign(enthalpy, enthalpy + nodes);
    c.linear.assign(linear, linear + nodes - 1);
    c.quadratic.assign(quadratic, quadratic + nodes - 1);
    c.k_temperature.assign(k_temperature, k_temperature + points);
    c.conductivity.assign(conductivity, conductivity + points);
    c.capacity = capacity;
    for (std::int64_t i = 0; i + 1 < nodes; ++i)
        c.segments.push_back({temperature[i], enthalpy[i], temperature[i + 1] - temperature[i], linear[i], quadratic[i]});
    c.segments.push_back({temperature[nodes - 1], enthalpy[nodes - 1], 0.0, 1.0, 0.0});
}

// All outer faces, sorted by cell.
void set_outer_faces(void* solver, std::int64_t count, const std::int64_t* cell,
                     const std::int64_t* axis, const double* temperature, const double* resistance) {
    auto& s = *static_cast<Solver*>(solver);
    for (std::int64_t i = 0; i < count; ++i)
        s.outer.push_back({static_cast<size_t>(cell[i]), static_cast<int>(axis[i]), temperature[i], resistance[i]});
    size_t face = 0;
    for (size_t row = 0; row <= s.nx * s.ny; ++row) {
        while (face < s.outer.size() && s.outer[face].cell < row * s.nz) ++face;
        s.row_first_outer[row] = face;
    }
}

void advance(void* solver, const double* h_old, const double* t_old, double* h_new, double* t_new,
             const Settings* settings, Report* report) {
    static_cast<Solver*>(solver)->advance(h_old, t_old, h_new, t_new, *settings, *report);
}

void advance_lines(void* solver, const double* h_old, const double* t_old, double* h_new,
                   double* t_new, const Settings* settings, std::int64_t order, Report* report) {
    static_cast<Solver*>(solver)->advance_lines(h_old, t_old, h_new, t_new, *settings, order, *report);
}

void free_solver(void* solver) { delete static_cast<Solver*>(solver); }
}
