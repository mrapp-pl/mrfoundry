// Volume of fluid on a staggered grid with a pressure projection. Only the liquid is computed.
// Equations and reasons: NOTES.md. All lengths inside are counted in cells where marked "cells".
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

#include <omp.h>

namespace {

using Index = std::int32_t;
using std::size_t;

enum Type : std::uint8_t { OPEN, WALL, SLIP, INLET, PRESSURE_INLET, OUTFLOW };
enum FaceKind : std::uint8_t { DYNAMIC, SOLID, FIXED, DEAD };
enum FaceState : std::uint8_t { UNKNOWN, KNOWN, BLOCKED };

constexpr int PAD = 2;               // ghost layers, needed by the slopes of the advection
constexpr double ALMOST_FULL = 1e-5;  // the missing part of such a cell is spread evenly in it
constexpr double DROP_END = 1e-2;     // the rear of a drop with less than this moves on as a whole
constexpr double TINY_FILL = 1e-12;  // below this a cell is set to empty, above 1 - this to full

struct Vec {
    double v[3];
    double operator[](int a) const { return v[a]; }
    double& operator[](int a) { return v[a]; }
};

// ---- a plane in the unit cube ---------------------------------------------------------------

// Volume of {x in unit cube : m.x <= a} for m >= 0, sum(m) = 1. Needs m sorted: m1 <= m2 <= m3.
double volume_below_sorted(double a, double m1, double m2, double m3) {
    if (a <= 0.0) return 0.0;
    if (a >= 1.0) return 1.0;
    const bool upper = a > 0.5;
    if (upper) a = 1.0 - a;
    const double m12 = m1 + m2;
    double v;
    if (a < m1) {
        v = a * a * a / (6.0 * m1 * m2 * m3);
    } else if (a < m2) {
        v = (3.0 * a * (a - m1) + m1 * m1) / (6.0 * m2 * m3);
    } else if (a >= m12) {  // only possible when m12 <= m3
        v = (a - 0.5 * m12) / m3;
    } else {
        // Here a - m2 < m1 and a - m3 < m1, so the divisions by m1 are harmless.
        const double b = a - m2, c = a > m3 ? a - m3 : 0.0;
        v = (3.0 * a * (a - m1) + m1 * m1) / (6.0 * m2 * m3) -
            (b * b * b + c * c * c) / (6.0 * m1 * m2 * m3);
    }
    return upper ? 1.0 - v : v;
}

double volume_below(double a, double x, double y, double z) {
    if (x > y) std::swap(x, y);
    if (y > z) std::swap(y, z);
    if (x > y) std::swap(x, y);
    return volume_below_sorted(a, x, y, z);
}

// The offset a for which volume_below is f: closed for the linear part, else a safe Newton search.
double plane_offset(double f, double x, double y, double z) {
    if (x > y) std::swap(x, y);
    if (y > z) std::swap(y, z);
    if (x > y) std::swap(x, y);
    const bool upper = f > 0.5;
    if (upper) f = 1.0 - f;
    double a = f * z + 0.5 * (x + y);
    if (a < x + y || a > 0.5) {
        double low = 0.0, high = 0.5;
        a = std::min(a, 0.25);
        for (int i = 0; i < 60; ++i) {
            const double e = volume_below_sorted(a, x, y, z) - f;
            if (std::abs(e) < 1e-14) break;
            (e > 0 ? high : low) = a;
            const double h = 1e-7;
            const double slope = (volume_below_sorted(a + h, x, y, z) - (e + f)) / h;
            double next = slope > 0 ? a - e / slope : low - 1.0;
            if (!(next > low && next < high)) next = 0.5 * (low + high);
            if (next == a) break;
            a = next;
        }
    }
    return upper ? 1.0 - a : a;
}

double limited(double p, double q) {  // slope from two differences: 0 at an extremum
    if (p * q <= 0.0) return 0.0;
    const double s = p > 0 ? 1.0 : -1.0;
    p = std::abs(p), q = std::abs(q);
    return s * std::min({2.0 * p, 2.0 * q, 0.5 * (p + q)});
}

struct Plane {
    double n[3];  // unit normal, from the liquid to the air
    double phi;   // distance of the cell center below the plane (cells), > 0 in the liquid
};

struct Params {
    double cfl, theta_min, tolerance, void_steps, capped_fill, wave_factor;
    double void_time_s;  // > 0: time in which an enclosed void closes, instead of void_steps
    double order;        // 1: slopes of the momentum advection, 0: plain upwind
    double static_head;  // 1: the inlet pressure is static, 0: it is the pressure at rest
    double threads, max_iterations;
};

struct Solver {
    int n[3], m[3];
    Index S[3];
    size_t size = 0;
    double dx, rho, nu, inlet_pressure, stop_time;
    Vec g, inlet_velocity;
    bool periodic[3];
    Params q;

    std::vector<std::uint8_t> type, band, solved, before, kind[3], state[3];
    std::vector<double> F, u[3], w[3], pk, flux;  // pk: pressure over density
    std::vector<Index> open, ghost, home, row, plane_of;
    std::vector<Index> cells, old_cells;
    std::vector<Plane> planes;

    // pressure system
    std::vector<Index> list, nb;
    std::vector<double> diag, inv, x, r, z, s, As, goal;

    double time = 0, dt_before = 0, inflow = 0, outflow = 0, clipped = 0, moved = 0;
    double iterations = 0, max_excess = 0, substeps = 0, not_converged = 0;
    double clock[5] = {0, 0, 0, 0, 0};
    std::int64_t steps = 0;
    bool inlet_on = true;

    Index at(int i, int j, int k) const {
        return static_cast<Index>((static_cast<size_t>(i + PAD) * m[1] + (j + PAD)) * m[2] + k + PAD);
    }
    static bool solid(std::uint8_t t) { return t == WALL || t == SLIP; }

    void setup(const int* shape, const std::uint8_t* types, const double* fill, const double* v0) {
        size = 1;
        for (int a = 0; a < 3; ++a) n[a] = shape[a], m[a] = n[a] + 2 * PAD, size *= m[a];
        S[2] = 1, S[1] = m[2], S[0] = m[1] * m[2];
        type.assign(size, SLIP), F.assign(size, 0), pk.assign(size, 0), flux.assign(size, 0);
        band.assign(size, 0), solved.assign(size, 0), before.assign(size, 0);
        row.assign(size, -1), plane_of.assign(size, -1);
        for (int a = 0; a < 3; ++a) {
            u[a].assign(size, 0), w[a].assign(size, 0), state[a].assign(size, 0), kind[a].assign(size, 0);
        }
        home.assign(size, -1);
        for (int i = -PAD; i < n[0] + PAD; ++i)
            for (int j = -PAD; j < n[1] + PAD; ++j)
                for (int k = -PAD; k < n[2] + PAD; ++k) {
                    int c[3] = {i, j, k};
                    bool outside = false, copy = true;
                    for (int a = 0; a < 3; ++a)
                        if (c[a] < 0 || c[a] >= n[a]) {
                            outside = true;
                            copy &= periodic[a];
                            c[a] = ((c[a] % n[a]) + n[a]) % n[a];
                        }
                    const Index here = at(i, j, k);
                    if (outside && !copy) continue;
                    const size_t from = (static_cast<size_t>(c[0]) * n[1] + c[1]) * n[2] + c[2];
                    type[here] = types[from];
                    F[here] = types[from] == OPEN ? fill[from] : 0.0;
                    home[here] = at(c[0], c[1], c[2]);
                    if (outside) ghost.push_back(here);
                    else if (types[from] == OPEN) open.push_back(here);
                }
        classify();
        for (int a = 0; a < 3; ++a)
            for (Index c : open)
                for (Index f : {c, c + S[a]})
                    if (kind[a][f] == DYNAMIC && (F[f] > 0 || F[f - S[a]] > 0))
                        u[a][f] = v0[a], state[a][f] = KNOWN;
        const size_t rows = open.size() + 1;
        list.reserve(rows), nb.assign(6 * rows, 0);
        for (auto* v : {&diag, &inv, &x, &r, &z, &s, &As, &goal}) v->assign(rows, 0.0);
        for (int a = 0; a < 3; ++a) copy_ghosts(u[a]), copy_ghosts(state[a]);
        make_band();
        classify_and_extrapolate();
    }

    template <class T>
    void copy_ghosts(std::vector<T>& v) {
        for (Index c : ghost) v[c] = v[home[c]];
    }

    void classify() {
        for (size_t c = 0; c < size; ++c) {
            if (type[c] == INLET && !inlet_on) type[c] = SLIP;
            if (type[c] != OPEN) F[c] = type[c] == INLET || type[c] == PRESSURE_INLET ? 1.0 : 0.0;
        }
        for (int a = 0; a < 3; ++a)
            for (size_t c = 0; c < size; ++c) {
                const std::uint8_t right = type[c];
                const std::uint8_t left = c >= static_cast<size_t>(S[a]) ? type[c - S[a]] : +SLIP;
                std::uint8_t k = DYNAMIC;
                if (solid(left) || solid(right)) k = SOLID;
                else if (left == INLET || right == INLET) k = FIXED;
                else if (left != OPEN && right != OPEN) k = DEAD;
                kind[a][c] = k;
                if (k == SOLID) u[a][c] = 0, state[a][c] = BLOCKED;
                if (k == FIXED) u[a][c] = inlet_velocity[a], state[a][c] = KNOWN;
            }
    }

    // ---- lists -------------------------------------------------------------------------------

    // cells: the wet cells and three rings of neighbors around them.
    void make_band() {
        for (Index c : cells) band[c] = 0;
        cells.clear();
        for (Index c : open)
            if (F[c] > 0) band[c] = 1, cells.push_back(c);
        // Cells beside an inlet get velocities before they hold liquid.
        if (steps == 0 || inlet_on || inlet_pressure != 0)
            for (Index c : open)
                if (!band[c])
                    for (int a = 0; a < 3; ++a)
                        for (Index f : {c - S[a], c + S[a]})
                            if (!band[c] && (type[f] == INLET || type[f] == PRESSURE_INLET))
                                band[c] = 2, cells.push_back(c);
        size_t begin = 0;
        for (int ring = 2; ring <= 4; ++ring) {
            const size_t end = cells.size();
            for (size_t i = begin; i < end; ++i)
                for (int a = 0; a < 3; ++a)
                    for (Index f : {cells[i] - S[a], cells[i] + S[a]}) {
                        const Index h = home[f];
                        if (h < 0 || band[h] || solid(type[h])) continue;
                        band[h] = static_cast<std::uint8_t>(ring);
                        cells.push_back(h);
                    }
            begin = end;
        }
    }

    // ---- interface ---------------------------------------------------------------------------

    double stencil_fill(Index c, int i, int j, int k) const {
        const Index f = c + i * S[0] + j * S[1] + k * S[2];
        if (!solid(type[f]) && type[f] != OUTFLOW) return F[f];
        // A wall has no liquid of its own: take the value beside it (right contact angle).
        // First with one of the offsets set to 0, and if that is a wall too, with two.
        const Index o[3] = {i * S[0], j * S[1], k * S[2]};
        for (int keep = 0; keep < 2; ++keep) {
            double sum = 0;
            int count = 0;
            for (int a = 0; a < 3; ++a) {
                if (!o[a]) continue;
                const Index h = keep ? c + o[a] : f - o[a];
                if (solid(type[h]) || type[h] == OUTFLOW) continue;
                sum += F[h], ++count;
            }
            if (count) return sum / count;
        }
        return F[c];
    }

    // The normal from the liquid to the air, not scaled. False when F has no slope.
    bool normal(Index c, double* out) const {
        double e[3] = {0, 0, 0};
        for (int i = -1; i <= 1; ++i)
            for (int j = -1; j <= 1; ++j)
                for (int k = -1; k <= 1; ++k) {
                    if (!i && !j && !k) continue;
                    const double f = stencil_fill(c, i, j, k);
                    const int wi = 2 - std::abs(i), wj = 2 - std::abs(j), wk = 2 - std::abs(k);
                    e[0] -= i * wj * wk * f, e[1] -= j * wi * wk * f, e[2] -= k * wi * wj * f;
                }
        const double sum = std::abs(e[0]) + std::abs(e[1]) + std::abs(e[2]);
        if (sum < 1e-9) return false;
        for (int a = 0; a < 3; ++a) out[a] = e[a] / sum;
        return true;
    }

    // Liquid volume (cells) in the slab of thickness `depth` at the side `side` (+1 or -1) of c.
    double slab(Index c, int a, int side, double depth) const {
        const double f = F[c];
        if (f >= 1.0) return depth;
        // Full but for the rest of the pressure solution: no surface worth a search.
        if (f > 1.0 - ALMOST_FULL) return f * depth;
        double e[3], v;
        // The rear of a falling drop far from solved cells: nothing follows it from behind. A
        // plane could keep it at that rear side, and it would hang there forever while its
        // velocity grows. So it is spread over the cell. Only along gravity: a film on a floor
        // must not leak upward this way.
        const bool rear =
            side * g[a] > 0 && !(F[c - side * S[a]] > 0.0) && !solved[c] && !near_solved(c);
        if (rear || !normal(c, e)) {
            // Spreading alone would leave a tail for hundreds of steps: the last bit goes at once.
            v = rear && f < DROP_END ? f : f * depth;
        } else {
            const double m0 = std::abs(e[0]), m1 = std::abs(e[1]), m2 = std::abs(e[2]);
            const double offset = plane_offset(f, m0, m1, m2);
            double k[3] = {m0, m1, m2};
            // In coordinates that grow toward the air the slab is [0, depth] or [1 - depth, 1].
            const bool far = e[a] * side > 0;
            const double b = offset - (far ? k[a] * (1.0 - depth) : 0.0);
            k[a] *= depth;
            const double sum = k[0] + k[1] + k[2];
            v = sum > 0 ? depth * volume_below(b / sum, k[0] / sum, k[1] / sum, k[2] / sum) : f * depth;
        }
        return std::clamp(v, std::max(0.0, f - (1.0 - depth)), std::min(f, depth));
    }

    void sweep(int a, double dt) {
        const double c0 = dt / dx;
        const Index sa = S[a];
        auto face_flux = [&](Index f) {
            const double courant = u[a][f] * c0;
            if (courant == 0.0) return 0.0;
            const Index donor = courant > 0 ? f - sa : f;
            if (F[donor] <= 0.0) return 0.0;
            return courant > 0 ? slab(donor, a, 1, courant) : -slab(donor, a, -1, -courant);
        };
        const Index count = static_cast<Index>(cells.size());
#pragma omp parallel for schedule(static) num_threads(threads())
        for (Index i = 0; i < count; ++i) {
            const Index c = cells[i];
            flux[c] = kind[a][c] == SOLID || kind[a][c] == DEAD ? 0.0 : face_flux(c);
        }
        copy_ghosts(flux);
        // A high face that belongs to a cell outside the band carries nothing: both sides are dry.
        for (Index c : cells) {
            const Index hi = c + sa;
            const double out = (home[hi] >= 0 && band[home[hi]] ? flux[hi] : 0.0), in = flux[c];
            const std::uint8_t t = type[c];
            if (t == OPEN) {
                F[c] += in - out + (before[c] ? (u[a][hi] - u[a][c]) * c0 : 0.0);
                if (type[c - sa] == INLET || type[c - sa] == PRESSURE_INLET) inflow += in;
                if (type[hi] == INLET || type[hi] == PRESSURE_INLET) inflow -= out;
                if (type[c - sa] == OUTFLOW) outflow -= in;
                if (type[hi] == OUTFLOW) outflow += out;
            }
        }
        copy_ghosts(F);
    }

    double throughflow(Index c) const {  // the larger of the inflow and the outflow speed sums
        double in = 0, out = 0;
        for (int a = 0; a < 3; ++a) {
            const double lo = u[a][c], hi = u[a][c + S[a]];
            (lo > 0 ? in : out) += std::abs(lo);
            (hi > 0 ? out : in) += std::abs(hi);
        }
        return std::max(in, out);
    }

    double largest_throughflow() const {
        double top = 0;
        for (Index c : cells)
            if (type[c] == OPEN && band[c] <= 2) top = std::max(top, throughflow(c));
        return top;
    }

    void move_liquid(double dt) {
        const int parts = std::max(1, static_cast<int>(std::ceil(largest_throughflow() * dt / (0.5 * dx))));
        substeps += parts;
        static constexpr int ORDER[6][3] = {{0, 1, 2}, {2, 1, 0}, {1, 2, 0}, {0, 2, 1}, {2, 0, 1}, {1, 0, 2}};
        for (int part = 0; part < parts; ++part) {
            if (part) make_band();
            const double h = dt / parts;
            for (Index c : cells) before[c] = F[c] > 0.5;
            const int* order = ORDER[(steps + part) % 6];
            for (int i = 0; i < 3; ++i) sweep(order[i], h);
            for (Index c : cells) {
                if (type[c] != OPEN || !before[c]) continue;
                double divergence = 0;
                for (int a = 0; a < 3; ++a) divergence += u[a][c + S[a]] - u[a][c];
                F[c] -= divergence * h / dx;
            }
            settle();
        }
        copy_ghosts(F);
    }

    // Liquid above 1 or below 0 goes to or comes from the neighbors, so that no volume is lost.
    void settle() {
        for (int pass = 0; pass < 8; ++pass) {
            bool again = false;
            for (Index c : cells) {
                if (type[c] != OPEN) continue;
                double& f = F[c];
                if (std::abs(f) < TINY_FILL) clipped -= f, f = 0;
                if (std::abs(f - 1.0) < TINY_FILL) clipped += 1.0 - f, f = 1.0;
                if (f >= 0.0 && f <= 1.0) continue;
                const bool over = f > 1.0;
                double room[6], total = 0;
                Index to[6];
                for (int k = 0; k < 6; ++k) {
                    to[k] = c + (k % 2 ? 1 : -1) * S[k / 2];
                    to[k] = home[to[k]];
                    room[k] = 0;
                    if (to[k] < 0 || type[to[k]] != OPEN || to[k] == c) continue;
                    room[k] = over ? std::max(0.0, 1.0 - F[to[k]]) : std::max(0.0, F[to[k]]);
                    total += room[k];
                }
                if (total <= 0) continue;
                const double all = over ? f - 1.0 : -f, part = std::min(all, total);
                for (int k = 0; k < 6; ++k) {
                    const double d = part * room[k] / total * (over ? 1.0 : -1.0);
                    if (d != 0.0) F[to[k]] += d, f -= d;
                }
                moved += part;
                again |= part < all;
            }
            if (!again) break;
        }
        double top = 0;
        for (Index c : cells)
            if (type[c] == OPEN) top = std::max(top, F[c] - 1.0);
        max_excess = std::max(max_excess, top);
    }

    // ---- velocity ----------------------------------------------------------------------------

    int threads() const { return static_cast<int>(q.threads); }

    // w = u + dt (gravity + viscosity - advection) on every face that touches a wet cell.
    void momentum(double dt) {
        const double c0 = dt / dx, visc = nu * dt / (dx * dx);
        const bool second = q.order > 0;
        const Index count = static_cast<Index>(cells.size());
#pragma omp parallel for schedule(static) num_threads(threads())
        for (Index i = 0; i < count; ++i) {
            const Index c = cells[i];
            for (int a = 0; a < 3; ++a) {
                w[a][c] = u[a][c];
                if (kind[a][c] != DYNAMIC || !(F[c] > 0 || F[c - S[a]] > 0)) continue;
                const double* v = u[a].data();
                const std::uint8_t* st = state[a].data();
                const double self = v[c];
                double rate = 0, friction = 0;
                for (int d = 0; d < 3; ++d) {
                    const Index sd = S[d];
                    // cell: the cell that is crossed on the way to the face f when d == a. Behind a
                    // pressure inlet lies the metal of the basin, which moves on with the metal in
                    // front; a wall there would make the inlet accelerate it from rest once more.
                    auto value = [&](Index f, double other, Index cell) {
                        if (st[f] == KNOWN) return v[f];
                        return st[f] == BLOCKED && d == a && type[cell] != PRESSURE_INLET ? 0.0 : other;
                    };
                    double hi, lo;
                    const double up = value(c + sd, self, c), down = value(c - sd, self, c - sd);
                    if (d == a) {
                        hi = 0.5 * (self + up), lo = 0.5 * (self + down);
                    } else {
                        auto cross = [&](Index f) {
                            const Index e = f - S[a];
                            const bool p = state[d][f] != UNKNOWN, o = state[d][e] != UNKNOWN;
                            if (p && o) return 0.5 * (u[d][f] + u[d][e]);
                            return p ? u[d][f] : o ? u[d][e] : 0.0;
                        };
                        hi = cross(c + sd), lo = cross(c);
                    }
                    const double slope = second ? limited(up - self, self - down) : 0.0;
                    if (hi > 0) {
                        rate += hi * 0.5 * (1.0 - hi * c0) * slope;
                    } else if (hi < 0) {
                        const double b = second ? limited(value(c + 2 * sd, up, c + sd) - up, up - self) : 0.0;
                        rate += hi * (up - 0.5 * (1.0 + hi * c0) * b - self);
                    }
                    if (lo < 0) {
                        rate += lo * 0.5 * (1.0 + lo * c0) * slope;
                    } else if (lo > 0) {
                        const double b = second ? limited(self - down, down - value(c - 2 * sd, down, c - 2 * sd)) : 0.0;
                        rate -= lo * (down + 0.5 * (1.0 - lo * c0) * b - self);
                    }
                    for (Index f : {c - sd, c + sd}) {
                        if (st[f] == KNOWN) friction += v[f] - self;
                        else if (st[f] == BLOCKED && d == a)
                            friction -= type[f < c ? f : c] == PRESSURE_INLET ? 0.0 : self;
                        else if (st[f] == BLOCKED)  // the wall lies half a cell away
                            friction -= self * ((type[f] == WALL) + (type[f - S[a]] == WALL));
                    }
                }
                w[a][c] = self - c0 * rate + visc * friction + dt * g[a];
            }
        }
        for (int a = 0; a < 3; ++a) {
            for (Index c : cells) std::swap(u[a][c], w[a][c]);  // w keeps the old velocity
            copy_ghosts(u[a]);
        }
    }

    // ---- which cells get a pressure ----------------------------------------------------------

    void find_planes() {
        for (Index c : plane_cells) plane_of[c] = -1;
        plane_cells.clear(), planes.clear();
        for (Index c : cells) {
            if (type[c] != OPEN || F[c] <= 1e-6 || F[c] >= 1.0 - ALMOST_FULL) continue;
            double e[3];
            if (!normal(c, e)) continue;
            Plane p;
            const double offset = plane_offset(F[c], std::abs(e[0]), std::abs(e[1]), std::abs(e[2]));
            const double length = std::sqrt(e[0] * e[0] + e[1] * e[1] + e[2] * e[2]);
            for (int a = 0; a < 3; ++a) p.n[a] = e[a] / length;
            p.phi = (offset - 0.5) / length;
            plane_of[c] = static_cast<Index>(planes.size());
            planes.push_back(p), plane_cells.push_back(c);
        }
        copy_ghosts(plane_of);
    }

    // Distance (cells) from the center of c to the surface, > 0 in the liquid.
    double depth(Index c) const {
        if (plane_of[c] >= 0) return planes[plane_of[c]].phi;
        double sum = 0, weight = 0;
        for (int i = -1; i <= 1; ++i)
            for (int j = -1; j <= 1; ++j)
                for (int k = -1; k <= 1; ++k) {
                    const Index f = c + i * S[0] + j * S[1] + k * S[2];
                    if (plane_of[f] < 0) continue;
                    const Plane& p = planes[plane_of[f]];
                    const int d2 = i * i + j * j + k * k;
                    const double wgt = 1.0 / (d2 * d2);
                    sum += wgt * (p.phi + i * p.n[0] + j * p.n[1] + k * p.n[2]), weight += wgt;
                }
        const double liquid = F[c] > 0.5 ? 1.0 : -1.0;
        const double d = weight > 0 ? sum / weight : 0.5 * liquid;
        return liquid > 0 ? std::max(d, 0.0) : std::min(d, -0.0);
    }

    // The surface of c looks at a wall right beside it: air is caught there and must go first.
    bool capped(Index c) const {
        if (plane_of[c] < 0 || F[c] >= q.capped_fill) return false;
        const Plane& p = planes[plane_of[c]];
        int a = 0;
        for (int d = 1; d < 3; ++d)
            if (std::abs(p.n[d]) > std::abs(p.n[a])) a = d;
        return solid(type[c + (p.n[a] > 0 ? S[a] : -S[a])]);
    }

    void choose_solved(double dt) {
        find_planes();
        list.clear();
        for (Index c : cells) {
            solved[c] = 0;
            if (type[c] != OPEN || !(F[c] > 0.5)) continue;
            double target = 0;  // wanted outflow of the cell in this step (cells)
            if (F[c] > 1.0) target = F[c] - 1.0;
            else if (F[c] < 1.0) {
                if (capped(c)) {
                    double out = 0;
                    for (int a = 0; a < 3; ++a) out += u[a][c + S[a]] - u[a][c];
                    if (F[c] - out * dt / dx < 1.0) continue;
                    target = F[c] - 1.0;
                } else {
                    bool enclosed = true;
                    for (int a = 0; a < 3 && enclosed; ++a)
                        for (Index f : {c - S[a], c + S[a]})
                            enclosed &= solid(type[f]) || F[f] > 0.5;
                    if (enclosed)
                        target = q.void_time_s > 0 ? (F[c] - 1.0) * std::min(1.0, dt / q.void_time_s)
                                                   : (F[c] - 1.0) / q.void_steps;
                }
            }
            solved[c] = 1;
            goal[list.size()] = target;
            list.push_back(c);
        }
        // The rows follow the order of the grid, as `cells` begins with the wet cells in that order.
        for (size_t i = 0; i < list.size(); ++i) row[list[i]] = static_cast<Index>(i);
        copy_ghosts(solved), copy_ghosts(row);
    }

    // Distance (cells) from the center of the solved cell c to the place of p = 0 toward f.
    double surface_distance(Index c, Index f) const {
        if (type[f] == OUTFLOW) return 0.5;
        // The same lowest depth in all directions: otherwise two short distances of one cell
        // contradict each other and a level surface at half a cell starts to move.
        const double here = std::max(depth(c), q.theta_min), there = depth(f);
        if (there >= 0.0 && F[f] > 0.5) return std::min(1.0 + there, 1.5);
        return std::max(here / (here - there), q.theta_min);
    }

    double inlet_head(double speed_in) const {
        const double s = std::max(0.0, speed_in);
        return inlet_pressure / rho - (q.static_head > 0 ? 0.0 : 0.5 * s * s);
    }

    // Make the velocity free of sources. dt: time over which the pressure acts; dt_move: the step.
    void project(double dt, double dt_move, const std::vector<double>* old) {
        const Index rows = static_cast<Index>(list.size());
        const double unit = dt / dx;
        std::vector<Cut>& cut = cuts;
        cut.clear();
        for (Index i = 0; i < rows; ++i) {
            const Index c = list[i];
            double d = 0, b = goal[i] * dx / dt_move;
            for (int k = 0; k < 6; ++k) {
                const int a = k / 2, side = k % 2 ? 1 : -1;
                const Index f = c + side * S[a], face = side > 0 ? f : c;
                b -= side * u[a][face];
                nb[6 * i + k] = rows;
                if (kind[a][face] != DYNAMIC) continue;
                if (solved[f]) {
                    if (row[f] == i) continue;
                    nb[6 * i + k] = row[f];
                    d += 1.0;
                } else {
                    double coefficient, value = 0;
                    if (type[f] == PRESSURE_INLET) {
                        coefficient = 1.0;
                        value = inlet_head(-side * old[a][face]) * unit;
                    } else {
                        coefficient = 1.0 / surface_distance(c, f);
                    }
                    d += coefficient, b += coefficient * value;
                    cut.push_back({face, i, static_cast<std::int8_t>(a), static_cast<std::int8_t>(side), coefficient, value});
                }
            }
            // The tiny extra term makes a region without any surface solvable.
            diag[i] = d > 0 ? d * (1.0 + 1e-11) : 1.0;
            x[i] = pk[c] * unit;
            r[i] = b;
        }
        solve(rows, q.tolerance * dx / dt_move);
        for (Index i = 0; i < rows; ++i) {
            const Index c = list[i];
            for (int a = 0; a < 3; ++a) {
                const Index o = nb[6 * i + 2 * a];
                if (o != rows) u[a][c] -= x[i] - x[o];
            }
        }
        for (const Cut& e : cut) u[e.axis][e.face] -= e.side * e.coefficient * (e.value - x[e.row]);
        // Between a pressure inlet and a cell that is not solved both pressures are known.
        if (inlet_pressure != 0)
            for (Index c : cells) {
                if (type[c] != OPEN || solved[c]) continue;
                for (int k = 0; k < 6; ++k) {
                    const int a = k / 2, side = k % 2 ? 1 : -1;
                    const Index f = c + side * S[a], face = side > 0 ? f : c;
                    if (type[f] != PRESSURE_INLET) continue;
                    const double head = inlet_head(-side * old[a][face]) * unit;
                    u[a][face] -= side * head / (0.5 + std::max(0.5, F[c]));
                }
            }
        for (Index c : cells) pk[c] = 0;
        for (Index i = 0; i < rows; ++i) pk[list[i]] = x[i] / unit;
    }

    // Conjugate gradients on: diag x - (sum of the solved neighbors) = r. Start value in x.
    void solve(Index rows, double limit) {
        if (!rows) return;
        x[rows] = z[rows] = s[rows] = 0;
        const int workers = threads();
        double worst = 0;
#pragma omp parallel for schedule(static) num_threads(workers) reduction(max : worst)
        for (Index i = 0; i < rows; ++i) {
            const Index* o = &nb[6 * i];
            r[i] -= diag[i] * x[i] - (x[o[0]] + x[o[1]] + x[o[2]] + x[o[3]] + x[o[4]] + x[o[5]]);
            worst = std::max(worst, std::abs(r[i]));
        }
        if (worst <= limit) return;
        // Incomplete triangular factors. Only the diagonal changes; 97 % of the dropped
        // entries is added to it, so that a constant vector is almost kept.
        std::vector<Index> part(workers + 1);
        for (int t = 0; t <= workers; ++t) part[t] = static_cast<Index>(static_cast<std::int64_t>(rows) * t / workers);
#pragma omp parallel num_threads(workers)
        {
            const int t = omp_get_thread_num();
            const Index begin = part[t], end = part[t + 1];
            for (Index i = begin; i < end; ++i) {
                double e = diag[i];
                for (int k = 0; k < 6; k += 2) {
                    const Index o = nb[6 * i + k];
                    if (o >= i || o < begin) continue;
                    int up = 0;
                    for (int l = 1; l < 6; l += 2) {
                        const Index p = nb[6 * o + l];
                        up += p > o && p < end;
                    }
                    e -= inv[o] * (1.0 + 0.97 * (up - 1));
                }
                if (e < 0.25 * diag[i]) e = diag[i];
                inv[i] = 1.0 / e;
            }
        }
        auto precondition = [&]() {
            double sum = 0;
#pragma omp parallel num_threads(workers) reduction(+ : sum)
            {
                const int t = omp_get_thread_num();
                const Index begin = part[t], end = part[t + 1];
                for (Index i = begin; i < end; ++i) {
                    double e = r[i];
                    for (int k = 0; k < 6; k += 2) {
                        const Index o = nb[6 * i + k];
                        if (o < i && o >= begin) e += z[o];
                    }
                    z[i] = e * inv[i];
                }
                for (Index i = end - 1; i >= begin; --i) {
                    double e = 0;
                    for (int k = 1; k < 6; k += 2) {
                        const Index o = nb[6 * i + k];
                        if (o > i && o < end) e += z[o];
                    }
                    z[i] += e * inv[i];
                    sum += z[i] * r[i];
                }
            }
            return sum;
        };
        double rz = precondition();
        std::copy(z.begin(), z.begin() + rows, s.begin());
        const int most = static_cast<int>(q.max_iterations);
        int it = 0;
        while (it < most) {
            ++it;
            double sAs = 0;
#pragma omp parallel for schedule(static) num_threads(workers) reduction(+ : sAs)
            for (Index i = 0; i < rows; ++i) {
                const Index* o = &nb[6 * i];
                As[i] = diag[i] * s[i] - (s[o[0]] + s[o[1]] + s[o[2]] + s[o[3]] + s[o[4]] + s[o[5]]);
                sAs += As[i] * s[i];
            }
            if (!(sAs > 0)) break;
            const double alpha = rz / sAs;
            worst = 0;
#pragma omp parallel for schedule(static) num_threads(workers) reduction(max : worst)
            for (Index i = 0; i < rows; ++i) {
                x[i] += alpha * s[i];
                r[i] -= alpha * As[i];
                worst = std::max(worst, std::abs(r[i]));
            }
            if (worst <= limit) break;
            const double next = precondition(), beta = next / rz;
            rz = next;
#pragma omp parallel for schedule(static) num_threads(workers)
            for (Index i = 0; i < rows; ++i) s[i] = z[i] + beta * s[i];
        }
        iterations += it;
        if (worst > limit) not_converged += 1;
    }

    // Faces of solved cells keep their velocity. Liquid that is too thin to be solved and lies far
    // from solved cells flies on its own. All other faces take the mean of their neighbors.
    void classify_and_extrapolate() {
        for (int a = 0; a < 3; ++a) {
            for (Index c : old_cells)
                if (kind[a][c] == DYNAMIC || kind[a][c] == DEAD) before_state(a, c);
            for (Index c : cells) {
                const Index e = c - S[a];
                // Along the opening of a pressure inlet: always as the metal beside it moves now.
                if (kind[a][c] == DEAD && (type[c] == PRESSURE_INLET || type[e] == PRESSURE_INLET))
                    state[a][c] = UNKNOWN, u[a][c] = 0;
                if (kind[a][c] != DYNAMIC) continue;
                bool keep = solved[c] || solved[e] || type[c] == PRESSURE_INLET || type[e] == PRESSURE_INLET;
                if (!keep) {
                    const Index donor = u[a][c] > 0 ? e : c;
                    keep = F[donor] > 0 && type[donor] == OPEN && !near_solved(donor);
                }
                state[a][c] = keep ? KNOWN : UNKNOWN;
                if (!keep) u[a][c] = 0;
            }
            copy_ghosts(state[a]), copy_ghosts(u[a]);
            pending.clear();
            for (Index c : cells)
                if (state[a][c] == UNKNOWN) pending.push_back(c);
            for (int layer = 0; layer < 3 && !pending.empty(); ++layer) {
                fresh.clear();
                size_t left = 0;
                for (Index c : pending) {
                    double sum = 0;
                    int count = 0;
                    for (int d = 0; d < 3; ++d)
                        for (Index f : {c - S[d], c + S[d]})
                            if (state[a][f] == KNOWN) sum += u[a][f], ++count;
                    if (count) fresh.push_back({c, sum / count});
                    else pending[left++] = c;
                }
                pending.resize(left);
                for (const auto& [c, value] : fresh) u[a][c] = value, state[a][c] = KNOWN;
                copy_ghosts(state[a]), copy_ghosts(u[a]);
            }
        }
        old_cells = cells;
    }

    void before_state(int a, Index c) {
        if (!band[c]) state[a][c] = UNKNOWN, u[a][c] = 0;
        if (!band[c]) solved[c] = 0, pk[c] = 0;
    }

    bool near_solved(Index c) const {
        for (int a = 0; a < 3; ++a)
            if (solved[c - S[a]] || solved[c + S[a]]) return true;
        return false;
    }

    // ---- one step ----------------------------------------------------------------------------

    double choose_step() const {
        double speed = largest_throughflow();
        if (inlet_on)
            speed = std::max(speed, std::abs(inlet_velocity[0]) + std::abs(inlet_velocity[1]) + std::abs(inlet_velocity[2]));
        const double pull = std::sqrt(g[0] * g[0] + g[1] * g[1] + g[2] * g[2]);
        const double way = q.cfl * dx;
        double dt = 2.0 * way / (speed + std::sqrt(speed * speed + 4.0 * pull * way) + 1e-300);
        dt = std::min(dt, dx * dx / (8.0 * nu + 1e-300));
        if (pull > 0) dt = std::min(dt, q.wave_factor * std::sqrt(dx / pull));
        return dt;
    }

    void step(double dt) {
        const double begin = omp_get_wtime();
        const double kick = 0.5 * (dt_before + dt);  // velocities live half a step off the fill
        make_band();
        for (int a = 0; a < 3; ++a) copy_ghosts(state[a]);
        momentum(kick);
        const double t1 = omp_get_wtime();
        choose_solved(dt);
        const double t2 = omp_get_wtime();
        project(kick, dt, w);
        const double t3 = omp_get_wtime();
        classify_and_extrapolate();
        const double t4 = omp_get_wtime();
        move_liquid(dt);
        const double t5 = omp_get_wtime();
        clock[0] += t1 - begin, clock[1] += t2 - t1, clock[2] += t3 - t2, clock[3] += t4 - t3, clock[4] += t5 - t4;
        time += dt, dt_before = dt, ++steps;
    }

    void advance(double until) {
        while (time < until * (1.0 - 1e-12)) {
            double goal_time = until;
            if (inlet_on && stop_time < until) {
                if (time >= stop_time * (1.0 - 1e-12)) {
                    inlet_on = false;
                    classify();
                    continue;
                }
                goal_time = stop_time;
            }
            const double left = goal_time - time;
            double dt = choose_step();
            if (dt >= left) dt = left;
            else if (2.0 * dt > left) dt = 0.5 * left;
            step(dt);
            if (dt == left) time = goal_time;
        }
    }

    struct Cut {
        Index face, row;
        std::int8_t axis, side;
        double coefficient, value;
    };
    std::vector<Cut> cuts;
    std::vector<Index> pending, plane_cells;
    std::vector<std::pair<Index, double>> fresh;

    template <class T>
    static double bytes(const std::vector<T>& v) {
        return static_cast<double>(v.capacity() * sizeof(T));
    }
    double memory() const {
        double b = bytes(type) + bytes(band) + bytes(solved) + bytes(before) + bytes(F) + bytes(pk) + bytes(flux);
        for (int a = 0; a < 3; ++a) b += bytes(kind[a]) + bytes(state[a]) + bytes(u[a]) + bytes(w[a]);
        for (auto* v : {&open, &ghost, &home, &row, &plane_of, &cells, &old_cells, &list, &nb, &pending, &plane_cells}) b += bytes(*v);
        for (auto* v : {&diag, &inv, &x, &r, &z, &s, &As, &goal}) b += bytes(*v);
        return b + bytes(planes) + bytes(cuts) + bytes(fresh);
    }
};

}  // namespace

extern "C" {

void* vof_create(const int* shape, const std::uint8_t* types, const double* fill, const double* v0,
                 const double* physics, const int* periodic, const double* params) {
    auto* s = new Solver;
    s->dx = physics[0], s->rho = physics[1], s->nu = physics[2];
    s->inlet_pressure = physics[3], s->stop_time = physics[4];
    for (int a = 0; a < 3; ++a) {
        s->g[a] = physics[5 + a], s->inlet_velocity[a] = physics[8 + a];
        s->periodic[a] = periodic[a] != 0;
    }
    std::memcpy(&s->q, params, sizeof(Params));
    s->setup(shape, types, fill, v0);
    return s;
}

void vof_destroy(void* p) { delete static_cast<Solver*>(p); }

void vof_advance(void* p, double time) { static_cast<Solver*>(p)->advance(time); }

void vof_fields(const void* p, double* fill, double* velocity, double* pressure) {
    const auto& s = *static_cast<const Solver*>(p);
    size_t o = 0;
    for (int i = 0; i < s.n[0]; ++i)
        for (int j = 0; j < s.n[1]; ++j)
            for (int k = 0; k < s.n[2]; ++k, ++o) {
                const Index c = s.at(i, j, k);
                const bool wet = s.type[c] == OPEN && s.F[c] > 0;
                fill[o] = wet ? s.F[c] : 0.0;
                pressure[o] = wet ? s.pk[c] * s.rho : 0.0;
                for (int a = 0; a < 3; ++a)
                    velocity[3 * o + a] = wet ? 0.5 * (s.u[a][c] + s.u[a][c + s.S[a]]) : 0.0;
            }
}

// time, steps, inflow, outflow (m3), bytes, clipped, moved (cells), iterations, largest F - 1,
// substeps, steps without convergence, seconds of the five parts of a step
void vof_numbers(const void* p, double* out) {
    const auto& s = *static_cast<const Solver*>(p);
    const double cell = s.dx * s.dx * s.dx;
    const double v[16] = {s.time, static_cast<double>(s.steps), s.inflow * cell, s.outflow * cell,
                          s.memory(), s.clipped, s.moved, s.iterations, s.max_excess, s.substeps,
                          s.not_converged, s.clock[0], s.clock[1], s.clock[2], s.clock[3], s.clock[4]};
    std::memcpy(out, v, sizeof v);
}
}
