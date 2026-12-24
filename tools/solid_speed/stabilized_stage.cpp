// One stage of a stabilized explicit step (stabilized_steps.py derives the method).
//
// Prototype of the solver speed study, not part of mrf-native. Plain C interface for ctypes, SI
// units, no fast-math, no fused multiply-add. The operator is that of
// mrfoundry.solid.update_step.NumpyUpdateStep: L(H) = (sum of K * (T_N - T_P)) / V.
//
// With Y the state of the last stage, X that of the stage before it and O that at the start of the
// super step, a stage computes
//
//     result = Y + momentum * (Y - X) + back * (O - Y) + step * L(Y) + step_start * L(O)
//
// X is read from the array that takes the result. The terms with O are for a scheme of second order
// only; L(O) is then stored by the first stage. The heat through a face is computed by one
// function from (lower cell, upper cell), also when two threads compute the same face, so what one
// cell gains the other loses to the last bit.
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <thread>
#include <vector>

namespace {

constexpr double kInfinity = std::numeric_limits<double>::infinity();

struct Material {
    std::vector<double> node_t, node_h, linear, curvature, at_t, k, k_slope;
    double low_h = 0.0, high_h = 0.0;  // of the temperature range of the run, rounding included
};

struct OuterFace {
    std::size_t cell;
    double area, half, temperature, resistance;
};

struct Problem {
    std::size_t nx, ny, nz;
    const std::uint8_t* ids;  // owned by the caller
    double volume, area[3], half[3];
    Material materials[256];
    std::vector<double> contact;
    std::size_t contact_size;
    std::vector<OuterFace> outer;  // sorted by cell
};

struct Report {
    double outer_heat = 0.0;  // W/K-weighted sum: W through the outer faces
    double lowest_t = kInfinity, highest_t = -kInfinity;
    std::int64_t outside = 0;
};

std::size_t segment_of(const std::vector<double>& nodes, double at, std::size_t guess) {
    if (guess + 1 < nodes.size() && nodes[guess] <= at && at < nodes[guess + 1]) return guess;
    const auto after = std::upper_bound(nodes.begin(), nodes.end(), at) - nodes.begin();
    return std::min<std::size_t>(after > 0 ? static_cast<std::size_t>(after) - 1 : 0,
                                 nodes.size() - 2);
}

// T(H). Beyond the ends the curve goes on as a straight line, so that a violation has a size.
double temperature_at(const Material& m, double h, std::size_t& segment) {
    const std::size_t last = m.linear.size() - 1;
    if (h < m.node_h.front()) {
        const double slope = (m.node_t[1] - m.node_t[0]) / m.linear[0];
        return m.node_t[0] + slope * (h - m.node_h[0]);
    }
    if (h >= m.node_h.back()) {
        const double rise = m.linear[last] * (1.0 + 2.0 * m.curvature[last]);
        return m.node_t.back() + (m.node_t[last + 1] - m.node_t[last]) / rise * (h - m.node_h.back());
    }
    segment = segment_of(m.node_h, h, segment);
    const double r = (h - m.node_h[segment]) / m.linear[segment];
    const double root = std::sqrt(std::max(1.0 + 4.0 * m.curvature[segment] * r, 0.0));
    const double s = std::min(2.0 * r / (1.0 + root), 1.0);
    const double left = m.node_t[segment], right = m.node_t[segment + 1];
    return s == 1.0 ? right : left + (right - left) * s;
}

void conductivity_of(const Problem& p, const double* t, std::size_t x, double* result) {
    const std::size_t plane = p.ny * p.nz;
    std::size_t segment = 0;
    for (std::size_t i = 0, cell = x * plane; i < plane; ++i, ++cell) {
        if (p.ids[cell] == 0) {
            result[i] = kInfinity;
            continue;
        }
        const Material& m = p.materials[p.ids[cell]];
        const double at = t[cell];
        if (at <= m.at_t.front()) {
            result[i] = m.k.front();
        } else if (at >= m.at_t.back()) {
            result[i] = m.k.back();
        } else {
            segment = segment_of(m.at_t, at, segment);
            result[i] = m.k[segment] + m.k_slope[segment] * (at - m.at_t[segment]);
        }
    }
}

// Heat in W from the upper into the lower cell of each of `count` faces.
void face_heat(const Problem& p, int axis, std::size_t count, std::size_t lower, std::size_t upper,
               const double* k_lower, const double* k_upper, const double* t, double* contact,
               double* heat) {
    for (std::size_t i = 0; i < count; ++i) {
        contact[i] = p.contact[p.ids[lower + i] * p.contact_size + p.ids[upper + i]];
    }
    const double area = p.area[axis], half = p.half[axis];
    const double *t_lower = t + lower, *t_upper = t + upper;
    for (std::size_t i = 0; i < count; ++i) {
        const double through = area / (half / k_lower[i] + contact[i] + half / k_upper[i]) *
                               (t_upper[i] - t_lower[i]);
        heat[i] = contact[i] < kInfinity ? through : 0.0;
    }
}

struct Stage {
    const double *y_h, *y_t, *o_h;
    double* rate_start;  // written by the first stage, read by the others; may be null
    double *new_h, *new_t;
    bool first;
    double momentum, back, step, step_start;
};

void run_planes(const Problem& p, const Stage& s, std::size_t begin, std::size_t end,
                Report& report) {
    const std::size_t ny = p.ny, nz = p.nz, plane = ny * nz;
    std::vector<double> k_here(plane), k_next(plane), x_heat(plane, 0.0), contact(nz), up(nz),
        y_low(nz), z_heat(nz), rate(nz);
    conductivity_of(p, s.y_t, begin, k_next.data());
    if (begin > 0) {
        conductivity_of(p, s.y_t, begin - 1, k_here.data());
        for (std::size_t y = 0; y < ny; ++y) {
            face_heat(p, 0, nz, (begin - 1) * plane + y * nz, begin * plane + y * nz,
                      k_here.data() + y * nz, k_next.data() + y * nz, s.y_t, contact.data(),
                      x_heat.data() + y * nz);
        }
    }
    auto face = std::lower_bound(p.outer.begin(), p.outer.end(), begin * plane,
                                 [](const OuterFace& f, std::size_t cell) { return f.cell < cell; });
    std::size_t segment = 0;
    double lost = 0.0;
    for (std::size_t x = begin; x < end; ++x) {
        std::swap(k_here, k_next);
        if (x + 1 < p.nx) conductivity_of(p, s.y_t, x + 1, k_next.data());
        std::fill(y_low.begin(), y_low.end(), 0.0);
        for (std::size_t y = 0; y < ny; ++y) {
            const std::size_t at = (x * ny + y) * nz;
            const double* k = k_here.data() + y * nz;
            double* x_low = x_heat.data() + y * nz;
            std::fill(up.begin(), up.end(), 0.0);
            if (x + 1 < p.nx) {
                face_heat(p, 0, nz, at, at + plane, k, k_next.data() + y * nz, s.y_t,
                          contact.data(), up.data());
            }
            for (std::size_t z = 0; z < nz; ++z) {
                rate[z] = up[z] - x_low[z];
                x_low[z] = up[z];
            }
            std::fill(up.begin(), up.end(), 0.0);
            if (y + 1 < ny) {
                face_heat(p, 1, nz, at, at + nz, k, k + nz, s.y_t, contact.data(), up.data());
            }
            for (std::size_t z = 0; z < nz; ++z) rate[z] += up[z] - y_low[z];
            std::swap(up, y_low);
            face_heat(p, 2, nz - 1, at, at + 1, k, k + 1, s.y_t, contact.data(), z_heat.data());
            z_heat[nz - 1] = 0.0;
            rate[0] += z_heat[0];
            for (std::size_t z = 1; z < nz; ++z) rate[z] += z_heat[z] - z_heat[z - 1];
            for (; face != p.outer.end() && face->cell < at + nz; ++face) {
                const std::size_t z = face->cell - at;
                const double through = face->area / (face->half / k[z] + face->resistance) *
                                       (face->temperature - s.y_t[face->cell]);
                rate[z] += through;
                const double term = through - lost, sum = report.outer_heat + term;
                lost = (sum - report.outer_heat) - term;
                report.outer_heat = sum;
            }
            // The update. `new_h` still holds the stage before the last one.
            const double *y_h = s.y_h + at, *o_h = s.o_h + at;
            double* new_h = s.new_h + at;
            const double per_volume = s.step / p.volume, start = s.step_start / p.volume;
            if (s.first) {
                for (std::size_t z = 0; z < nz; ++z) new_h[z] = y_h[z] + per_volume * rate[z];
                if (s.rate_start) std::copy(rate.begin(), rate.end(), s.rate_start + at);
            } else if (!s.rate_start) {
                for (std::size_t z = 0; z < nz; ++z) {
                    new_h[z] = y_h[z] + (s.momentum * (y_h[z] - new_h[z]) + per_volume * rate[z]);
                }
            } else {
                const double* rate_start = s.rate_start + at;
                for (std::size_t z = 0; z < nz; ++z) {
                    new_h[z] = y_h[z] + (s.momentum * (y_h[z] - new_h[z]) +
                                         s.back * (o_h[z] - y_h[z]) + per_volume * rate[z] +
                                         start * rate_start[z]);
                }
            }
            for (std::size_t z = 0; z < nz; ++z) {
                const std::uint8_t id = p.ids[at + z];
                if (id == 0) {
                    s.new_h[at + z] = s.new_t[at + z] = 0.0;
                    continue;
                }
                const Material& m = p.materials[id];
                const double t = temperature_at(m, new_h[z], segment);
                s.new_t[at + z] = t;
                report.lowest_t = std::min(report.lowest_t, t);
                report.highest_t = std::max(report.highest_t, t);
                report.outside += !(new_h[z] >= m.low_h && new_h[z] <= m.high_h);  // also NaN
            }
        }
    }
}

}  // namespace

extern "C" {

void* stage_new(const std::uint64_t* shape, const std::uint8_t* ids, const double* spacing,
                const double* contact, std::uint64_t contact_size) {
    auto* p = new Problem();
    p->nx = shape[0], p->ny = shape[1], p->nz = shape[2];
    p->ids = ids;
    p->volume = spacing[0] * spacing[1] * spacing[2];
    for (int axis = 0; axis < 3; ++axis) {
        p->area[axis] = p->volume / spacing[axis];
        p->half[axis] = spacing[axis] / 2.0;
    }
    p->contact.assign(contact, contact + contact_size * contact_size);
    p->contact_size = contact_size;
    return p;
}

void stage_delete(void* problem) { delete static_cast<Problem*>(problem); }

void stage_material(void* problem, std::uint64_t id, std::uint64_t nodes, const double* node_t,
                    const double* node_h, const double* linear, const double* quadratic,
                    double low_h, double high_h, std::uint64_t points, const double* at_t,
                    const double* k) {
    Material& m = static_cast<Problem*>(problem)->materials[id];
    m.node_t.assign(node_t, node_t + nodes);
    m.node_h.assign(node_h, node_h + nodes);
    m.linear.assign(linear, linear + nodes - 1);
    for (std::size_t i = 0; i + 1 < nodes; ++i) m.curvature.push_back(quadratic[i] / linear[i]);
    m.low_h = low_h, m.high_h = high_h;
    m.at_t.assign(at_t, at_t + points);
    m.k.assign(k, k + points);
    for (std::size_t i = 0; i + 1 < points; ++i) {
        m.k_slope.push_back((k[i + 1] - k[i]) / (at_t[i + 1] - at_t[i]));
    }
}

void stage_outer(void* problem, std::uint64_t count, const std::int64_t* cells, std::uint64_t axis,
                 double temperature, double resistance) {
    auto* p = static_cast<Problem*>(problem);
    for (std::size_t i = 0; i < count; ++i) {
        p->outer.push_back({static_cast<std::size_t>(cells[i]), p->area[axis], p->half[axis],
                            temperature, resistance});
    }
    std::stable_sort(p->outer.begin(), p->outer.end(),
                     [](const OuterFace& a, const OuterFace& b) { return a.cell < b.cell; });
}

// `report`: heat rate through the outer faces in W, lowest and highest new temperature. Returns
// the number of cells whose enthalpy is outside the range of the run.
std::int64_t stage_run(const void* problem, const double* y_h, const double* y_t, const double* o_h,
                       double* rate_start, double* new_h, double* new_t, int first, double momentum,
                       double back, double step, double step_start, std::uint64_t threads,
                       double* report) {
    const Problem& p = *static_cast<const Problem*>(problem);
    const Stage stage{y_h,        y_t,      o_h,  rate_start, new_h, new_t, first != 0, momentum,
                      back, step, step_start};
    const std::size_t workers = std::clamp<std::size_t>(threads, 1, p.nx);
    std::vector<Report> parts(p.nx);
    if (workers == 1) {
        run_planes(p, stage, 0, p.nx, parts[0]);
    } else {
        std::vector<std::thread> pool;
        for (std::size_t w = 0; w < workers; ++w) {
            pool.emplace_back([&, w] {
                run_planes(p, stage, w * p.nx / workers, (w + 1) * p.nx / workers, parts[w]);
            });
        }
        for (std::thread& worker : pool) worker.join();
    }
    Report all;
    for (const Report& part : parts) {
        all.outer_heat += part.outer_heat;
        all.lowest_t = std::min(all.lowest_t, part.lowest_t);
        all.highest_t = std::max(all.highest_t, part.highest_t);
        all.outside += part.outside;
    }
    report[0] = all.outer_heat, report[1] = all.lowest_t, report[2] = all.highest_t;
    return all.outside;
}

}  // extern "C"
