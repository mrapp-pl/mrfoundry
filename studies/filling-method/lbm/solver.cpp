// Free-surface lattice Boltzmann method on D3Q19 with central moments. Prototype.
//
// Everything in this file is in lattice units: cell width 1, time step 1, reference density 1,
// speed of sound squared CS2 = 1/3. solver.py holds the conversion from and to SI.
// NOTES.md derives the equations; the numbers "eq. n" below point to it.
//
// The grid has one ghost layer of slip cells; index = (i * sy + j) * sz + k.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace {

constexpr int Q = 19;
constexpr double CS2 = 1.0 / 3.0;

// Direction 0 rests, 1 to 6 are the faces, 7 to 18 the edges. Opposites are neighbors in the list.
constexpr int C[Q][3] = {{0, 0, 0},  {1, 0, 0},  {-1, 0, 0},  {0, 1, 0},  {0, -1, 0},
                         {0, 0, 1},  {0, 0, -1}, {1, 1, 0},   {-1, -1, 0}, {1, -1, 0},
                         {-1, 1, 0}, {1, 0, 1},  {-1, 0, -1}, {1, 0, -1}, {-1, 0, 1},
                         {0, 1, 1},  {0, -1, -1}, {0, 1, -1}, {0, -1, 1}};
constexpr int opposite(int i) { return i == 0 ? 0 : ((i - 1) ^ 1) + 1; }

int direction(int x, int y, int z) {
    for (int i = 0; i < Q; ++i)
        if (C[i][0] == x && C[i][1] == y && C[i][2] == z) return i;
    return -1;
}

// Cell types of common/case.py.
enum Kind : uint8_t { OPEN = 0, WALL = 1, SLIP = 2, INLET = 3, PRESSURE = 4, OUTFLOW = 5 };
// State of an open cell. SOLID stands for every cell that is not open.
enum State : uint8_t { GAS = 0, INTERFACE = 1, LIQUID = 2, SOLID = 3 };
// Where an incoming population comes from.
enum Source : uint8_t { STREAM, BOUNCE, FROM_INLET, FROM_PRESSURE, FROM_OUTFLOW, SLIP_EDGE };
// What a cell touches.
enum Touch : uint8_t { TOUCH_INLET = 1, TOUCH_OUTFLOW = 2 };

struct Links {
    int32_t cell[Q];      // cell the incoming population i left
    int32_t neighbor[Q];  // cell at x + c_i (periodic axes wrapped)
    uint8_t dir[Q];       // direction in which it left that cell
    uint8_t source[Q];
    uint8_t touch;
};

struct Options {
    double gravity[3];
    double inlet_velocity[3];
    double inlet_pressure;  // over reference density
    double viscosity;
    double smagorinsky;         // C of nu_t = C^2 |S|
    double bulk_rate;           // relaxation rate of the trace
    double odd_rate;            // relaxation rate of the third moments; 0: from `magic`
    double magic;               // (1/w_shear - 1/2) (1/w_odd - 1/2)
    double fourth_rate;         // relaxation rate of the fourth moments
    double max_speed;           // clamp
    double fill_margin;         // a cell changes type at -margin and 1 + margin
    double surface_correction;  // 1: pressure 0 at the true surface, 0: halfway along the link
    double gradient_filter;     // weight of the new value of the surface pressure gradient
    double lonely_fill;         // interface cell without liquid neighbor is emptied below this
    double total_head;          // 1: inlet pressure is that of liquid at rest, 0: at the inlet itself
    double hop_droplets;        // 1: cells without liquid neighbor fly
    double wet_links;           // 1: links across the surface count as wet, 0: mean fraction
    double aimed_excess;        // 1: excess mass goes along the surface normal, 0: to all sides
    double loose_spray;         // 1: interface cells without liquid or without gas neighbor are at gauge 0
    double light_neighbors;     // a cell with less than this part of the liquid of its neighbor
                                // pulls it only by its share; 0: every interface cell pulls fully
    double free_edges;          // 1: no drag at the outer edges of slip walls
};

struct Stats {  // extremes and mean over all steps, except the two counts of cells
    double max_speed = 0, min_density = 1, max_density = 1, mean_viscosity = 0, max_viscosity = 0;
    double clamped = 0, liquid_cells = 0, interface_cells = 0;
};

struct Surface {  // density at the middle of link c: a + b . c   (eq. 21)
    double a, b[3];
    double n[3];  // out of the liquid; 0 where the fill has no gradient
    bool overdrawn;  // mass below zero: gives no more
};

// Equilibrium populations from the moments of the Maxwell distribution (eq. 9).
inline void equilibrium(double rho, const double* u, double* f) {
    const double x = CS2 + u[0] * u[0], y = CS2 + u[1] * u[1], z = CS2 + u[2] * u[2];
    f[0] = rho * (1 - x - y - z + x * y + x * z + y * z);
    f[1] = 0.5 * rho * (x + u[0]) * (1 - y - z);
    f[2] = 0.5 * rho * (x - u[0]) * (1 - y - z);
    f[3] = 0.5 * rho * (y + u[1]) * (1 - x - z);
    f[4] = 0.5 * rho * (y - u[1]) * (1 - x - z);
    f[5] = 0.5 * rho * (z + u[2]) * (1 - x - y);
    f[6] = 0.5 * rho * (z - u[2]) * (1 - x - y);
    const double q = 0.25 * rho;
    f[7] = q * (x + u[0]) * (y + u[1]);
    f[8] = q * (x - u[0]) * (y - u[1]);
    f[9] = q * (x + u[0]) * (y - u[1]);
    f[10] = q * (x - u[0]) * (y + u[1]);
    f[11] = q * (x + u[0]) * (z + u[2]);
    f[12] = q * (x - u[0]) * (z - u[2]);
    f[13] = q * (x + u[0]) * (z - u[2]);
    f[14] = q * (x - u[0]) * (z + u[2]);
    f[15] = q * (y + u[1]) * (z + u[2]);
    f[16] = q * (y - u[1]) * (z - u[2]);
    f[17] = q * (y + u[1]) * (z - u[2]);
    f[18] = q * (y - u[1]) * (z + u[2]);
}

struct Pair {  // moments in a plane (a, b): sums of c_a^p c_b^q f over its four edge directions
    double m22, m21, m12, m11;
};
inline Pair pair_moments(const double* f) {
    return {f[0] + f[1] + f[2] + f[3], f[0] - f[1] - f[2] + f[3], f[0] - f[1] + f[2] - f[3],
            f[0] + f[1] - f[2] - f[3]};
}

class Solver {
  public:
    Solver(const int* shape, const uint8_t* cell_type, const int* periodic, const Options& options,
           int threads)
        : o_(options), threads_(threads) {
        for (int a = 0; a < 3; ++a) {
            n_[a] = shape[a];
            periodic_[a] = periodic[a] != 0;
        }
        sz_ = n_[2] + 2;
        sy_ = n_[1] + 2;
        size_ = static_cast<size_t>(n_[0] + 2) * sy_ * sz_;
        for (int i = 0; i < Q; ++i) offset_[i] = (C[i][0] * sy_ + C[i][1]) * sz_ + C[i][2];
        kind_.assign(size_, SLIP);
        for (int i = 0; i < n_[0]; ++i)
            for (int j = 0; j < n_[1]; ++j)
                for (int k = 0; k < n_[2]; ++k)
                    kind_[at(i, j, k)] = cell_type[(static_cast<size_t>(i) * n_[1] + j) * n_[2] + k];
        state_.assign(size_, SOLID);
        for (size_t x = 0; x < size_; ++x)
            if (kind_[x] == OPEN) state_[x] = GAS;
        f_.assign(size_ * Q, 0.0);
        g_.assign(size_ * Q, 0.0);
        rho_.assign(size_, 1.0);
        u_.assign(size_ * 3, 0.0);
        mass_.assign(size_, 0.0);
        eps_.assign(size_, 0.0);
        gradient_.assign(size_, 0.0);
        hop_.assign(size_ * 3, 0.0F);
        mark_.assign(size_, 0);
        index_.assign(size_, 0);
        build_links();
        set_relaxation();
    }

    // fill, density over reference and velocity of the open cells at time 0.
    void start(const double* fill, const double* rho, const double* velocity) {
        for (int i = 0; i < n_[0]; ++i)
            for (int j = 0; j < n_[1]; ++j)
                for (int k = 0; k < n_[2]; ++k) {
                    const size_t s = (static_cast<size_t>(i) * n_[1] + j) * n_[2] + k;
                    const size_t x = at(i, j, k);
                    if (kind_[x] != OPEN) continue;
                    state_[x] = fill[s] <= 0 ? GAS : (fill[s] >= 1 ? LIQUID : INTERFACE);
                    rho_[x] = rho[s];
                    mass_[x] = fill[s] * rho[s];
                    for (int a = 0; a < 3; ++a) u_[3 * x + a] = velocity[a];
                }
        std::vector<size_t> touched;
        for (size_t x = 0; x < size_; ++x) {
            if (state_[x] != LIQUID) continue;
            bool air = touches(x) & TOUCH_OUTFLOW;
            for (int i = 1; i < Q; ++i) air |= state_[partner(x, i)] == GAS;
            if (air) touched.push_back(x);
        }
        for (size_t x : touched) state_[x] = INTERFACE;
        open_inlets();
        double f[Q];
        for (size_t x = 0; x < size_; ++x) {
            if (state_[x] != LIQUID && state_[x] != INTERFACE) continue;
            fresh(rho_[x], &u_[3 * x], f);
            for (int i = 0; i < Q; ++i) f_[x * Q + i] = f[i];
        }
        // The filtered pressure gradient starts at its value, or a pool at rest would get a push.
        const double filter = o_.gradient_filter;
        o_.gradient_filter = 1.0;
        prepare_surface();
        o_.gradient_filter = filter;
    }

    void stop_inlet() {
        for (auto& k : kind_)
            if (k == INLET) k = SLIP;
        build_links();
    }

    void step() {
        prepare_surface();
        sweep();
        f_.swap(g_);
        change_types();
        if (o_.hop_droplets > 0) fly();
    }

    void fields(double* fill, double* velocity, double* pressure, bool geometric) const {
        for (int i = 0; i < n_[0]; ++i)
            for (int j = 0; j < n_[1]; ++j)
                for (int k = 0; k < n_[2]; ++k) {
                    const size_t s = (static_cast<size_t>(i) * n_[1] + j) * n_[2] + k;
                    const size_t x = at(i, j, k);
                    const bool wet = state_[x] == LIQUID || state_[x] == INTERFACE;
                    fill[s] = !wet ? 0.0 : mass_[x];
                    if (geometric && wet)
                        fill[s] = state_[x] == LIQUID ? 1.0 : std::clamp(mass_[x] / rho_[x], 0.0, 1.0);
                    const bool shown = wet && mass_[x] > 0;
                    for (int a = 0; a < 3; ++a) velocity[3 * s + a] = shown ? u_[3 * x + a] : 0.0;
                    pressure[s] = shown ? CS2 * (rho_[x] - 1.0) : 0.0;
                }
    }

    double inflow() const { return inflow_; }
    double outflow() const { return outflow_; }
    Stats stats() const { return stats_; }

    size_t bytes() const {
        return size_ * (2 * Q * 8 + 8 /*rho*/ + 24 /*u*/ + 8 /*mass*/ + 8 /*eps*/ + 8 /*gradient*/ +
                        12 /*hop*/ + 8 /*special, index*/ + 3 /*kind, state, mark*/) +
               links_.size() * sizeof(Links);
    }

  private:
    size_t at(int i, int j, int k) const {
        return (static_cast<size_t>(i + 1) * sy_ + (j + 1)) * sz_ + (k + 1);
    }
    uint8_t touches(size_t x) const { return special_[x] < 0 ? 0 : links_[special_[x]].touch; }
    // Cell that exchanges populations with x across direction i (x itself at a wall).
    size_t partner(size_t x, int i) const {
        return special_[x] < 0 ? x + offset_[i] : links_[special_[x]].cell[opposite(i)];
    }

    static bool solid(uint8_t k) { return k == WALL || k == SLIP; }

    void build_links() {
        links_.clear();
        inlet_faces_ = 0;
        special_.assign(size_, -1);
        for (int i = 0; i < n_[0]; ++i)
            for (int j = 0; j < n_[1]; ++j)
                for (int k = 0; k < n_[2]; ++k) {
                    const size_t x = at(i, j, k);
                    if (kind_[x] != OPEN) continue;
                    const int p[3] = {i, j, k};
                    Links l{};
                    bool plain = true;
                    for (int d = 0; d < Q; ++d) {
                        int q[3];
                        for (int a = 0; a < 3; ++a) {
                            q[a] = p[a] + C[d][a];
                            if (periodic_[a]) q[a] = (q[a] + n_[a]) % n_[a];
                        }
                        l.neighbor[d] = static_cast<int32_t>(at(q[0], q[1], q[2]));
                        plain &= l.neighbor[d] == static_cast<int64_t>(x) + offset_[d] &&
                                 kind_[l.neighbor[d]] == OPEN;
                    }
                    if (plain) continue;
                    for (int d = 0; d < Q; ++d) connect(x, d, l);
                    special_[x] = static_cast<int32_t>(links_.size());
                    links_.push_back(l);
                }
    }

    // What happens to the population that leaves x in direction d, and so what comes back as the
    // population opposite(d). NOTES.md, "Walls".
    void connect(size_t x, int d, Links& l) {
        const int in = opposite(d);
        auto set = [&](size_t cell, int dir, Source s) {
            l.cell[in] = static_cast<int32_t>(cell);
            l.dir[in] = static_cast<uint8_t>(dir);
            l.source[in] = s;
            if (s == FROM_INLET || s == FROM_PRESSURE) l.touch |= TOUCH_INLET;
            if (s == FROM_OUTFLOW) l.touch |= TOUCH_OUTFLOW;
        };
        const uint8_t target = kind_[l.neighbor[d]];
        if (d < 7) {
            if (target == OPEN) set(l.neighbor[d], in, STREAM);
            else if (target == INLET) set(x, d, FROM_INLET);
            else if (target == PRESSURE) {
                set(x, d, FROM_PRESSURE);
                ++inlet_faces_;
                for (int a = 0; a < 3; ++a) inlet_normal_[a] = C[in][a];
            }
            else if (target == OUTFLOW) set(x, d, FROM_OUTFLOW);
            else set(x, d, BOUNCE);
            return;
        }
        int part[2], m = 0, axis[2];
        for (int a = 0; a < 3; ++a)
            if (C[d][a] != 0) {
                int c[3] = {0, 0, 0};
                c[a] = C[d][a];
                axis[m] = a;
                part[m++] = direction(c[0], c[1], c[2]);
            }
        const uint8_t ka = kind_[l.neighbor[part[0]]], kb = kind_[l.neighbor[part[1]]];
        for (uint8_t k : {ka, kb}) {
            if (k == INLET) return set(x, d, FROM_INLET);
            if (k == PRESSURE) return set(x, d, FROM_PRESSURE);
        }
        if (target == OPEN) {
            if (solid(ka) && solid(kb)) return set(x, d, BOUNCE);  // no leak across an edge
            return set(l.neighbor[d], in, STREAM);
        }
        if (ka == OUTFLOW || kb == OUTFLOW) return set(x, d, FROM_OUTFLOW);
        if (target == OUTFLOW && ka == OPEN && kb == OPEN) return set(x, d, FROM_OUTFLOW);
        // Specular reflection at a slip wall: the normal part of the velocity turns around and
        // the population goes on along the wall.
        for (int s = 0; s < 2; ++s) {
            const uint8_t normal = s == 0 ? ka : kb, along = s == 0 ? kb : ka;
            if (normal == SLIP && target == SLIP && along == OPEN) {
                // It came from the cell along the wall, where it left toward the wall as well.
                int c[3] = {-C[d][0], -C[d][1], -C[d][2]};
                c[axis[s]] = -c[axis[s]];
                return set(l.neighbor[part[1 - s]], direction(c[0], c[1], c[2]), STREAM);
            }
        }
        // The outer edge of a slip body has no normal: bounce back, but without drag (eq. 24).
        const bool edge = o_.free_edges > 0 && target == SLIP && ka == OPEN && kb == OPEN;
        set(x, d, edge ? SLIP_EDGE : BOUNCE);
    }

    void set_relaxation() {
        tau0_ = 0.5 + o_.viscosity / CS2;
        odd_ = o_.odd_rate;
        if (odd_ <= 0) odd_ = 1.0 / (0.5 + o_.magic / (tau0_ - 0.5));
    }

    // Cells in front of an inlet are never gas: the liquid needs a cell to enter.
    void open_inlets() {
        double f[Q];
        for (size_t x = 0; x < size_; ++x) {
            if (state_[x] != GAS || !(touches(x) & TOUCH_INLET)) continue;
            state_[x] = INTERFACE;
            rho_[x] = 1.0;
            mass_[x] = 0.0;
            fresh(1.0, &u_[3 * x], f);
            for (int i = 0; i < Q; ++i) f_[x * Q + i] = f[i];
        }
    }

    // Populations after a collision at equilibrium: the first moment holds half a push (eq. 14).
    void fresh(double rho, const double* u, double* f) const {
        equilibrium(rho, u, f);
        for (int i = 1; i < Q; ++i) {
            const double w = i < 7 ? 1.0 / 18 : 1.0 / 36;
            f[i] += 1.5 * w *
                    (C[i][0] * o_.gravity[0] + C[i][1] * o_.gravity[1] + C[i][2] * o_.gravity[2]);
        }
    }

    // Liquid fraction seen in direction i, with walls that continue the surface at a right angle.
    double fill_toward(size_t x, int i) const {
        if (special_[x] < 0) return eps_[x + offset_[i]];
        const Links& l = links_[special_[x]];
        auto value = [&](int d, double& v) {
            const uint8_t k = kind_[l.neighbor[d]];
            if (solid(k)) return false;
            v = k == OPEN ? eps_[l.neighbor[d]] : (k == OUTFLOW ? 0.0 : 1.0);
            return true;
        };
        double v = 0;
        if (value(i, v)) return v;
        if (i < 7) return eps_[x];
        double sum = 0;
        int count = 0;
        for (int a = 0; a < 3; ++a) {
            if (C[i][a] == 0) continue;
            const int d = 2 * a + (C[i][a] > 0 ? 1 : 2);
            if (value(d, v)) {
                sum += v;
                ++count;
            }
        }
        return count ? sum / count : eps_[x];
    }

    // Before the sweep: liquid fractions, and where the surface lies in each interface cell.
    void prepare_surface() {
        interface_.clear();
        for (size_t x = 0; x < size_; ++x) {
            if (state_[x] == INTERFACE) {
                eps_[x] = std::clamp(mass_[x] / rho_[x], 0.0, 1.0);
                index_[x] = static_cast<int32_t>(interface_.size());
                interface_.push_back(x);
            } else {
                eps_[x] = state_[x] == LIQUID ? 1.0 : 0.0;
            }
        }
        surface_.resize(interface_.size());
#pragma omp parallel for num_threads(threads_) schedule(static)
        for (size_t s = 0; s < interface_.size(); ++s) surface_[s] = locate(interface_[s]);
    }

    Surface locate(size_t x) {
        uint8_t mark = 0;
        for (int i = 1; i < Q; ++i) {
            const uint8_t s = state_[partner(x, i)];
            if (s == GAS) mark |= 1;
            if (s == LIQUID) mark |= 2;
        }
        if (touches(x) & TOUCH_OUTFLOW) mark |= 1;
        mark_[x] = mark;
        Surface flat{1.0, {0, 0, 0}, {0, 0, 0}, mass_[x] <= -o_.fill_margin * rho_[x]};
        double n[3] = {0, 0, 0};
        for (int i = 1; i < Q; ++i) {
            const double w = (i < 7 ? 2.0 : 1.0) * fill_toward(x, i);
            for (int a = 0; a < 3; ++a) n[a] -= w * C[i][a];
        }
        const double length = std::sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
        if (length < 1e-6) {
            gradient_[x] = 0;
            return flat;
        }
        double largest = 0;
        for (double& v : n) {
            v /= length;
            largest = std::max(largest, std::abs(v));
        }
        const double d = (eps_[x] - 0.5) * largest;  // center to surface, eq. 19
        // The cell with liquid that lies best below the surface gives the pressure gradient.
        int best = 0;
        double depth = 0;
        for (int i = 1; i < Q; ++i) {
            const size_t y = partner(x, i);
            if (y == x || state_[y] == GAS || state_[y] == SOLID) continue;
            const double down = -(n[0] * C[i][0] + n[1] * C[i][1] + n[2] * C[i][2]);
            const double cosine = i < 7 ? down : down / std::sqrt(2.0);
            if (cosine > depth + 1e-9) {
                depth = cosine;
                best = i;
            }
        }
        double gradient = 0;
        if (depth > 0.7) {
            const double down = best < 7 ? depth : depth * std::sqrt(2.0);
            gradient = (rho_[partner(x, best)] - 1.0) / std::max(0.5, d + down);
        }
        gradient_[x] += o_.gradient_filter * (gradient - gradient_[x]);
        const double s = std::max(0.0, o_.surface_correction) * gradient_[x];
        // Density at x - c/2: s * (depth below the surface) = s * (d + n . c / 2).
        return {1.0 + s * d, {0.5 * s * n[0], 0.5 * s * n[1], 0.5 * s * n[2]}, {n[0], n[1], n[2]}, flat.overdrawn};
    }

    void sweep() {
        double in_total = 0, out_total = 0, pressure_total = 0, clamped = 0, viscosity = 0;
        {
            double e[Q], v[3];
            for (int a = 0; a < 3; ++a) v[a] = intake_ * inlet_normal_[a];
            equilibrium(1.0, v, e);
            for (int i = 0; i < Q; ++i) inlet_even_[i] = e[i] + e[opposite(i)];
        }
        double top_speed2 = 0, low = 1e300, high = -1e300, top_viscosity = 0, liquid = 0;
#pragma omp parallel for num_threads(threads_) schedule(static) \
    reduction(+ : in_total, out_total, pressure_total, clamped, viscosity, liquid) \
    reduction(max : top_speed2, high, top_viscosity) reduction(min : low)
        for (size_t x = 0; x < size_; ++x) {
            const uint8_t state = state_[x];
            if (state != LIQUID && state != INTERFACE) continue;
            double f[Q];
            if (state == LIQUID && special_[x] < 0) {
                f[0] = f_[x * Q];
                for (int i = 1; i < Q; ++i) f[i] = f_[(x - offset_[i]) * Q + i];
            } else {
                double in = 0, out = 0;
                gather(x, state, f, in, out, pressure_total);
                in_total += in;
                out_total += out;
            }
            double nu = 0;
            clamped += collide(x, f, nu);
            if (state == INTERFACE && o_.loose_spray > 0 && mark_[x] != 3) {
                // Films and drops thinner than a cell (no liquid neighbor): only their mass and
                // velocity are known. Holes smaller than a cell (no gas neighbor): the air in them
                // has the gauge pressure 0, so they draw liquid until they are full.
                // The mass is kept apart, so the density can go back to that of the gas.
                rho_[x] = 1.0;
                fresh(1.0, &u_[3 * x], &g_[x * Q]);
            }
            if (state == LIQUID) {
                mass_[x] = rho_[x];
                viscosity += nu;
                liquid += 1;
                top_viscosity = std::max(top_viscosity, nu);
                low = std::min(low, rho_[x]);
                high = std::max(high, rho_[x]);
            }
            const double* u = &u_[3 * x];
            top_speed2 = std::max(top_speed2, u[0] * u[0] + u[1] * u[1] + u[2] * u[2]);
        }
        // Mean speed through the pressure inlet, for the next step. All pressure inlets count as one.
        intake_ = inlet_faces_ > 0 ? pressure_total / inlet_faces_ : 0.0;
        inflow_ += in_total;
        outflow_ += out_total;
        stats_.max_speed = std::max(stats_.max_speed, std::sqrt(top_speed2));
        if (liquid > 0) {
            stats_.min_density = std::min(stats_.min_density, low);
            stats_.max_density = std::max(stats_.max_density, high);
            stats_.max_viscosity = std::max(stats_.max_viscosity, top_viscosity);
            viscosity_sum_ += viscosity;
            liquid_sum_ += liquid;
            stats_.mean_viscosity = viscosity_sum_ / liquid_sum_;
        }
        stats_.clamped += clamped;
        stats_.liquid_cells = liquid;
        stats_.interface_cells = static_cast<double>(interface_.size());
    }

    // Share of the link between two interface cells that lies in the liquid (eq. 18). A link along
    // the surface sees the mean fraction, one across it is wet as soon as one cell is. i and j are
    // the directions at both ends; they differ in the part that a slip wall has turned around,
    // which must not count, or the two cells would disagree and mass would be lost.
    double wetted(const Surface& s, const Surface& t, int i, int j, double e, double f) const {
        double across = 0, c2 = 0;
        for (int a = 0; a < 3; ++a) {
            if (C[i][a] != C[j][a]) continue;
            across += C[i][a] * 0.5 * (s.n[a] + t.n[a]);
            c2 += C[i][a] * C[i][a];
        }
        across = std::min(1.0, across * across / c2) * o_.wet_links;
        return (1 - across) * 0.5 * (e + f) + across * std::max(e, f);
    }

    // Incoming populations of a cell at a wall or at the surface, and its change of mass.
    void gather(size_t x, uint8_t state, double* f, double& in, double& out,
                double& pressure_in) {
        const Links* l = special_[x] < 0 ? nullptr : &links_[special_[x]];
        const double* own = &f_[x * Q];
        const double* u = &u_[3 * x];
        const bool interface = state == INTERFACE;
        const Surface s = interface ? surface_[index_[x]] : Surface{1.0, {0, 0, 0}, {0, 0, 0}, false};
        double even[Q];
        bool have_even = false;
        // f_eq(i) + f_eq(opposite i) at density 1 and the velocity of the cell.
        auto pressure_side = [&](int i, double rho) {
            if (!have_even) {
                double e[Q];
                equilibrium(1.0, u, e);
                for (int d = 1; d < Q; ++d) even[d] = e[d] + e[opposite(d)];
                have_even = true;
            }
            return rho * even[i] - own[opposite(i)];
        };
        double change = 0, leave = 0;
        f[0] = own[0];
        for (int i = 1; i < Q; ++i) {
            const int back = opposite(i);
            const uint8_t source = l ? l->source[i] : static_cast<uint8_t>(STREAM);
            if (source == STREAM) {
                const size_t y = l ? l->cell[i] : x - offset_[i];
                const int dir = l ? l->dir[i] : i;
                const double surface =
                    s.a + s.b[0] * C[i][0] + s.b[1] * C[i][1] + s.b[2] * C[i][2];
                if (state_[y] == GAS) {
                    f[i] = pressure_side(i, surface);
                    continue;
                }
                f[i] = f_[y * Q + dir];
                if (!interface) continue;
                if (state_[y] == LIQUID) {
                    change += f[i] - own[back];
                } else {
                    // Interface to interface (eq. 17). A cell without gas neighbor only takes, one
                    // without liquid neighbor only gives: stray cells vanish.
                    double exchange = f[i] - own[back];
                    const uint8_t a = mark_[x], b = mark_[y];
                    if (a != b) {
                        const bool gives = (a == 1 && eps_[x] < o_.lonely_fill) || b == 2;
                        const bool takes = (b == 1 && eps_[y] < o_.lonely_fill) || a == 2;
                        if (gives && !takes) exchange = -own[back];
                        if (takes && !gives) exchange = f[i];
                    }
                    const Surface& t = surface_[index_[y]];
                    if (exchange < 0 ? s.overdrawn : t.overdrawn) exchange = 0;
                    change += wetted(s, t, i, dir, eps_[x], eps_[y]) * exchange;
                    // Populations know nothing of the liquid fraction: a nearly empty cell would
                    // brake a full one like a full neighbor. It acts by its share, the rest is gas.
                    // Above the limit light_neighbors the neighbor counts in full.
                    if (eps_[y] < o_.light_neighbors * eps_[x]) {
                        const double share = eps_[y] / (o_.light_neighbors * eps_[x]);
                        f[i] = share * f[i] + (1 - share) * pressure_side(i, surface);
                    }
                }
            } else if (source == BOUNCE) {
                f[i] = own[back];
            } else if (source == SLIP_EDGE) {
                // The population returns as from a wall that moves with the liquid; what it gains
                // the population at rest loses, so mass stays and no drag is left.
                const double push = (C[i][0] * u[0] + C[i][1] * u[1] + C[i][2] * u[2]) / 6;
                f[i] = own[back] + push;
                f[0] -= push;
            } else if (source == FROM_INLET) {
                const double w = i < 7 ? 1.0 / 18 : 1.0 / 36;
                const double* v = o_.inlet_velocity;
                const double push = 6 * w * (C[i][0] * v[0] + C[i][1] * v[1] + C[i][2] * v[2]);
                f[i] = own[back] + push;
                change += push;
                in += push;
            } else if (source == FROM_PRESSURE) {
                // The inlet pressure holds at the center of the inlet cell, half a link away.
                const double* g = o_.gravity;
                const double drop = 0.5 * (C[i][0] * g[0] + C[i][1] * g[1] + C[i][2] * g[2]);
                // Uniform inflow at the mean speed: with the speed of each cell a fast cell would
                // take in more momentum and get faster still.
                const double head = intake_ > 0 ? o_.total_head * 0.5 * intake_ * intake_ : 0.0;
                const double p = o_.inlet_pressure + drop - head;
                f[i] = (1.0 + p / CS2) * inlet_even_[i] - own[back];
                change += f[i] - own[back];
                in += f[i] - own[back];
                pressure_in += f[i] - own[back];
            } else {
                f[i] = pressure_side(i, 1.0);
                leave += own[back] - f[i];
            }
        }
        if (!interface) return;
        if (leave > 0) {  // air, not liquid, comes back through an outflow
            leave *= eps_[x];
            change -= leave;
            out += leave;
        }
        mass_[x] += change;
    }

    // Collision in central moments (eq. 10 to 16). Returns 1 when the speed was cut.
    double collide(size_t x, const double* f, double& nu) {
        const Pair a = pair_moments(f + 7), b = pair_moments(f + 11), c = pair_moments(f + 15);
        const double mxx = f[1] + f[2] + a.m22 + b.m22;
        const double myy = f[3] + f[4] + a.m22 + c.m22;
        const double mzz = f[5] + f[6] + b.m22 + c.m22;
        const double jx = f[1] - f[2] + a.m12 + b.m12;
        const double jy = f[3] - f[4] + a.m21 + c.m12;
        const double jz = f[5] - f[6] + b.m21 + c.m21;
        const double rho = f[0] + f[1] + f[2] + f[3] + f[4] + f[5] + f[6] + a.m22 + b.m22 + c.m22;
        const double *g = o_.gravity, inverse = 1.0 / rho;
        double u = (jx + 0.5 * g[0]) * inverse, v = (jy + 0.5 * g[1]) * inverse,
               w = (jz + 0.5 * g[2]) * inverse, cut = 0;
        const double speed2 = u * u + v * v + w * w;
        if (speed2 > o_.max_speed * o_.max_speed) {
            const double s = o_.max_speed / std::sqrt(speed2);
            u *= s;
            v *= s;
            w *= s;
            cut = 1;
        }
        rho_[x] = rho;
        u_[3 * x] = u;
        u_[3 * x + 1] = v;
        u_[3 * x + 2] = w;

        // Second central moments, their trace and their part without trace.
        const double kxx = mxx - 2 * u * jx + u * u * rho, kyy = myy - 2 * v * jy + v * v * rho,
                     kzz = mzz - 2 * w * jz + w * w * rho;
        const double kxy = a.m11 - u * jy - v * jx + u * v * rho,
                     kxz = b.m11 - u * jz - w * jx + u * w * rho,
                     kyz = c.m11 - v * jz - w * jy + v * w * rho;
        const double third = (kxx + kyy + kzz) / 3;
        const double dxx = kxx - third, dyy = kyy - third, dzz = kzz - third;
        const double norm =
            std::sqrt(2 * (dxx * dxx + dyy * dyy + dzz * dzz +
                           2 * (kxy * kxy + kxz * kxz + kyz * kyz)));
        const double k = o_.smagorinsky * o_.smagorinsky * norm * inverse * 4.5;  // eq. 16
        const double tau = 0.5 * (tau0_ + std::sqrt(tau0_ * tau0_ + 4 * k));
        nu = CS2 * (tau - 0.5);
        const double keep = 1 - 1 / tau;
        const double trace = third + o_.bulk_rate * (CS2 * rho - third);
        const double sxx = trace + keep * dxx, syy = trace + keep * dyy, szz = trace + keep * dzz;
        const double sxy = keep * kxy, sxz = keep * kxz, syz = keep * kyz;

        const double rest = 1 - odd_, push = (1 - 0.5 * odd_) * CS2;
        double e[Q];
        const double hx = 0.5 * g[0], hy = 0.5 * g[1], hz = 0.5 * g[2];
        // One plane after the other: third and fourth moments, back to raw moments, populations.
        auto plane = [&](const Pair& m, double p, double q, double jp, double jq, double mpp,
                         double mqq, double spp, double sqq, double spq, double hp, double hq,
                         double gp, double gq, double* out) {
            double t21 = push * gq, t12 = push * gp, t22 = rho * CS2 * CS2;
            if (rest != 0) {
                t21 += rest * (m.m21 - q * mpp - 2 * p * m.m11 + 2 * p * q * jp + p * p * jq -
                               p * p * q * rho);
                t12 += rest * (m.m12 - p * mqq - 2 * q * m.m11 + 2 * p * q * jq + q * q * jp -
                               p * q * q * rho);
            }
            if (o_.fourth_rate != 1.0)
                t22 += (1 - o_.fourth_rate) *
                       (m.m22 - 2 * q * m.m21 - 2 * p * m.m12 + q * q * mpp + p * p * mqq +
                        4 * p * q * m.m11 - 2 * p * q * q * jp - 2 * p * p * q * jq +
                        p * p * q * q * rho - rho * CS2 * CS2);
            const double r11 = spq + p * hq + q * hp + p * q * rho;
            const double r21 =
                t21 + q * spp + 2 * p * spq + 2 * p * q * hp + p * p * hq + p * p * q * rho;
            const double r12 =
                t12 + p * sqq + 2 * q * spq + 2 * p * q * hq + q * q * hp + p * q * q * rho;
            const double r22 = t22 + 2 * q * t21 + 2 * p * t12 + q * q * spp + p * p * sqq +
                               4 * p * q * spq + 2 * p * q * q * hp + 2 * p * p * q * hq +
                               p * p * q * q * rho;
            out[0] = 0.25 * (r22 + r12 + r21 + r11);
            out[1] = 0.25 * (r22 - r12 - r21 + r11);
            out[2] = 0.25 * (r22 + r12 - r21 - r11);
            out[3] = 0.25 * (r22 - r12 + r21 - r11);
            return Pair{r22, r21, r12, r11};
        };
        const Pair ra = plane(a, u, v, jx, jy, mxx, myy, sxx, syy, sxy, hx, hy, g[0], g[1], e + 7);
        const Pair rb = plane(b, u, w, jx, jz, mxx, mzz, sxx, szz, sxz, hx, hz, g[0], g[2], e + 11);
        const Pair rc = plane(c, v, w, jy, jz, myy, mzz, syy, szz, syz, hy, hz, g[1], g[2], e + 15);
        const double rxx = sxx + 2 * u * hx + u * u * rho, ryy = syy + 2 * v * hy + v * v * rho,
                     rzz = szz + 2 * w * hz + w * w * rho;
        const double qx = 0.5 * (rxx - ra.m22 - rb.m22), ox = 0.5 * (rho * u + hx - ra.m12 - rb.m12);
        const double qy = 0.5 * (ryy - ra.m22 - rc.m22), oy = 0.5 * (rho * v + hy - ra.m21 - rc.m12);
        const double qz = 0.5 * (rzz - rb.m22 - rc.m22), oz = 0.5 * (rho * w + hz - rb.m21 - rc.m21);
        e[0] = rho - rxx - ryy - rzz + ra.m22 + rb.m22 + rc.m22;
        e[1] = qx + ox;
        e[2] = qx - ox;
        e[3] = qy + oy;
        e[4] = qy - oy;
        e[5] = qz + oz;
        e[6] = qz - oz;
        std::memcpy(&g_[x * Q], e, sizeof e);
        return cut;
    }

    // Full and empty cells change type; what they hold too much or too little goes to neighbors.
    void change_types() {
        filled_.clear();
        emptied_.clear();
        const double m = o_.fill_margin;
        for (size_t x : interface_) {
            const double e = mass_[x], r = rho_[x];
            const uint8_t t = touches(x);
            const bool gas = mark_[x] & 1, liquid = mark_[x] & 2;
            if (t & TOUCH_OUTFLOW) {  // stays an interface cell; what is too much leaves
                if (e > r) {
                    outflow_ += e - r;
                    mass_[x] = r;
                }
                if (e < -m * r && !(t & TOUCH_INLET)) emptied_.push_back(x);
                continue;
            }
            if (e > (1 + m) * r || (!gas && e > (1 - 0.1) * r)) filled_.push_back(x);
            else if (!(t & TOUCH_INLET) && (e < -m * r || (!liquid && gas && mark_[x] == 1 &&
                                                           e < o_.lonely_fill * r && has_mate(x))))
                emptied_.push_back(x);
        }
        if (filled_.empty() && emptied_.empty()) return;

        for (size_t x : filled_) mark_[x] = 4;
        // 1. A cell next to one that fills up must not become gas.
        size_t kept = 0;
        for (size_t x : emptied_) {
            bool stay = false;
            for (int i = 1; i < Q; ++i) stay |= mark_[partner(x, i)] == 4 && partner(x, i) != x;
            if (!stay) emptied_[kept++] = x;
        }
        emptied_.resize(kept);
        // 2. Gas around the filled cells becomes interface, at the mean state of its neighbors.
        born_.clear();
        for (size_t x : filled_)
            for (int i = 1; i < Q; ++i) {
                const size_t y = partner(x, i);
                if (state_[y] == GAS && mark_[y] != 8) {
                    mark_[y] = 8;
                    born_.push_back(y);
                }
            }
        for (size_t y : born_) {
            double r = 0, u[3] = {0, 0, 0}, f[Q];
            int count = 0;
            for (int i = 1; i < Q; ++i) {
                const size_t z = partner(y, i);
                if (state_[z] != LIQUID && state_[z] != INTERFACE) continue;
                r += rho_[z];
                for (int a = 0; a < 3; ++a) u[a] += u_[3 * z + a];
                ++count;
            }
            rho_[y] = r / count;
            for (int a = 0; a < 3; ++a) u_[3 * y + a] = u[a] / count;
            mass_[y] = 0;
            gradient_[y] = 0;
            for (int a = 0; a < 3; ++a) hop_[3 * y + a] = 0;
            fresh(rho_[y], &u_[3 * y], f);
            std::memcpy(&f_[y * Q], f, sizeof f);
        }
        for (size_t y : born_) {
            state_[y] = INTERFACE;
            mark_[y] = 0;
        }
        for (size_t x : filled_) state_[x] = LIQUID;
        // 3. Liquid around the emptied cells becomes interface; it is full.
        for (size_t x : emptied_) state_[x] = GAS;
        for (size_t x : emptied_)
            for (int i = 1; i < Q; ++i) {
                const size_t y = partner(x, i);
                if (state_[y] == LIQUID) {
                    state_[y] = INTERFACE;
                    mass_[y] = rho_[y];
                    gradient_[y] = 0;
                }
            }
        // 4. Excess mass goes in equal parts to the interface cells around.
        for (size_t x : filled_) {
            mark_[x] = 0;
            if (state_[x] != LIQUID) continue;
            const double excess = mass_[x] - rho_[x];
            if (hand_out(x, excess)) mass_[x] = rho_[x];
            else lost_ += excess, mass_[x] = rho_[x];
        }
        for (size_t x : emptied_) {
            if (!hand_out(x, mass_[x])) lost_ += mass_[x];
            mass_[x] = 0;
        }
        if (lost_ != 0) spread_lost();
    }

    bool has_mate(size_t x) const {
        for (int i = 1; i < Q; ++i) {
            const size_t y = partner(x, i);
            if (y != x && state_[y] == INTERFACE) return true;
        }
        return false;
    }

    // What a full cell has too much moves on out of the liquid, what an empty cell lacks is taken
    // from the liquid side; in equal parts where no interface cell lies that way.
    bool hand_out(size_t x, double excess) {
        const double* n = surface_[index_[x]].n;
        double share[Q], total = 0;
        int count = 0;
        for (int i = 1; i < Q; ++i) {
            const size_t y = partner(x, i);
            share[i] = 0;
            if (y == x || state_[y] != INTERFACE) continue;
            ++count;
            const double along = n[0] * C[i][0] + n[1] * C[i][1] + n[2] * C[i][2];
            share[i] = std::max(0.0, (excess > 0 ? along : -along) / (i < 7 ? 1.0 : std::sqrt(2.0)));
            if (share[i] < 1e-9) share[i] = 0;
            total += share[i];
        }
        if (!count) return false;
        const bool aimed = o_.aimed_excess > 0 && total > 0;
        for (int i = 1; i < Q; ++i) {
            const size_t y = partner(x, i);
            if (y == x || state_[y] != INTERFACE) continue;
            mass_[y] += excess * (aimed ? share[i] / total : 1.0 / count);
        }
        return true;
    }

    // Mass without a neighbor to take it goes to all interface cells; kept until there is one.
    void spread_lost() {
        std::vector<size_t> cells;
        for (size_t x = 0; x < size_; ++x)
            if (state_[x] == INTERFACE) cells.push_back(x);
        if (cells.empty()) return;
        for (size_t x : cells) mass_[x] += lost_ / static_cast<double>(cells.size());
        moved_far_ += std::abs(lost_);
        lost_ = 0;
    }

    // Interface cells exchange no mass with gas, so a cell without liquid neighbors would hang in
    // the air. It is moved as a whole, one cell whenever its path since the last move reaches one.
    void fly() {
        for (size_t x : interface_) {
            if (state_[x] != INTERFACE || (touches(x) & TOUCH_INLET)) continue;
            bool loose = true;
            for (int i = 1; i < Q && loose; ++i) loose = state_[partner(x, i)] != LIQUID;
            float* h = &hop_[3 * x];
            if (!loose) {
                h[0] = h[1] = h[2] = 0;
                continue;
            }
            int axis = -1;
            for (int a = 0; a < 3; ++a) {
                h[a] += static_cast<float>(u_[3 * x + a]);
                if (std::abs(h[a]) >= 1 && (axis < 0 || std::abs(h[a]) > std::abs(h[axis]))) axis = a;
            }
            if (axis < 0) continue;
            const int d = 2 * axis + (h[axis] > 0 ? 1 : 2);
            const size_t y = special_[x] < 0 ? x + offset_[d]
                                             : static_cast<size_t>(links_[special_[x]].neighbor[d]);
            if (kind_[y] == OPEN && state_[y] == INTERFACE) {  // wait until it has moved on
                h[axis] = h[axis] > 0 ? 1.0F : -1.0F;
            } else if (state_[y] != GAS && kind_[y] != OUTFLOW) {  // a wall
                h[axis] = 0;
            } else {
                hops_.push_back({x, y, axis});
            }
        }
        // All leave before any arrives, so the order of the cells does not matter.
        for (const Hop& p : hops_) state_[p.from] = GAS;
        for (const Hop& p : hops_) {
            float* h = &hop_[3 * p.from];
            const double m = mass_[p.from];
            const double* u = &u_[3 * p.from];
            mass_[p.from] = 0;
            if (kind_[p.to] == OUTFLOW) {
                outflow_ += m;
            } else if (state_[p.to] == INTERFACE) {  // two meet: one drop with their momentum
                const double a = std::max(mass_[p.to], 1e-12), b = std::max(m, 1e-12);
                for (int c = 0; c < 3; ++c) {
                    double& v = u_[3 * p.to + c];
                    v = (a * v + b * u[c]) / (a + b);
                    hop_[3 * p.to + c] = 0;
                }
                mass_[p.to] += m;
            } else {
                state_[p.to] = INTERFACE;
                mass_[p.to] = m;
                gradient_[p.to] = 0;
                rho_[p.to] = 1.0;
                for (int c = 0; c < 3; ++c) {
                    u_[3 * p.to + c] = u[c];
                    hop_[3 * p.to + c] = h[c];
                }
                hop_[3 * p.to + p.axis] -= h[p.axis] > 0 ? 1.0F : -1.0F;
            }
            h[0] = h[1] = h[2] = 0;
        }
        double f[Q];
        for (const Hop& p : hops_) {
            if (kind_[p.to] == OUTFLOW) continue;
            fresh(1.0, &u_[3 * p.to], f);
            std::memcpy(&f_[p.to * Q], f, sizeof f);
        }
        hops_.clear();
    }

    struct Hop {
        size_t from, to;
        int axis;
    };
    std::vector<Hop> hops_;
    Options o_;
    int threads_;
    int n_[3];
    bool periodic_[3];
    int sy_, sz_;
    int64_t offset_[Q];
    size_t size_;
    double tau0_ = 0, odd_ = 1;
    std::vector<uint8_t> kind_, state_, mark_;
    std::vector<int32_t> special_, index_;
    std::vector<Links> links_;
    std::vector<double> f_, g_, rho_, u_, mass_, eps_, gradient_;
    std::vector<float> hop_;
    std::vector<size_t> interface_, filled_, emptied_, born_;
    std::vector<Surface> surface_;
    double intake_ = 0, inlet_normal_[3] = {0, 0, 0}, inlet_even_[Q];
    int inlet_faces_ = 0;
    double viscosity_sum_ = 0, liquid_sum_ = 0;
    double inflow_ = 0, outflow_ = 0, lost_ = 0, moved_far_ = 0;
    Stats stats_{};

  public:
    double lost() const { return lost_; }
    double moved_far() const { return moved_far_; }
};

}  // namespace

extern "C" {
void* lbm_create(const int* shape, const uint8_t* cell_type, const int* periodic,
                 const double* options, int threads) {
    Options o;
    static_assert(sizeof(Options) == 25 * sizeof(double));
    std::memcpy(&o, options, sizeof o);
    return new Solver(shape, cell_type, periodic, o, threads);
}
void lbm_destroy(void* s) { delete static_cast<Solver*>(s); }
void lbm_start(void* s, const double* fill, const double* rho, const double* velocity) {
    static_cast<Solver*>(s)->start(fill, rho, velocity);
}
void lbm_steps(void* s, int64_t count) {
    for (int64_t i = 0; i < count; ++i) static_cast<Solver*>(s)->step();
}
void lbm_stop_inlet(void* s) { static_cast<Solver*>(s)->stop_inlet(); }
void lbm_fields(void* s, double* fill, double* velocity, double* pressure, int geometric) {
    static_cast<Solver*>(s)->fields(fill, velocity, pressure, geometric != 0);
}
// inflow, outflow, mass without a place, mass moved far, then Stats.
void lbm_totals(void* s, double* out) {
    const auto* p = static_cast<Solver*>(s);
    out[0] = p->inflow();
    out[1] = p->outflow();
    out[2] = p->lost();
    out[3] = p->moved_far();
    const Stats t = p->stats();
    std::memcpy(out + 4, &t, sizeof t);
}
int64_t lbm_bytes(void* s) { return static_cast<int64_t>(static_cast<Solver*>(s)->bytes()); }
}
