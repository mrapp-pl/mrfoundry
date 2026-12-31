#include "filling_flow.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <numeric>
#include <stdexcept>
#include <string>

// Rounding: see triangle_bvh.cpp. The result must not depend on how a compiler joins operations.
#if defined(_MSC_VER)
#pragma fp_contract(off)
#endif

namespace mrfoundry::native {

namespace {

using Index = PressureSystem::Index;

constexpr std::size_t kLayers = 2;  // of solid cells around the grid
constexpr std::uint8_t kOnlyBefore = 255;  // mark of a cell that was near the liquid a step ago
constexpr double kNormalSize = 1e-9;       // a smaller sum of differences has no direction
constexpr std::array<std::array<std::size_t, 3>, 6> kSweeps{
    {{0, 1, 2}, {2, 1, 0}, {1, 2, 0}, {0, 2, 1}, {2, 0, 1}, {1, 0, 2}}};

// Slope from two differences: their mean, at most twice the smaller, 0 at an extremum.
inline double limited(double p, double q) {
    if (!(p * q > 0.0)) {
        return 0.0;
    }
    const double size =
        std::min(2.0 * std::min(std::abs(p), std::abs(q)), 0.5 * std::abs(p + q));
    return std::copysign(size, p);
}

// ---- a plane in a unit cube: mrfoundry.flow.surface_planes ----------------------------------

std::array<double, 3> sorted(double x, double y, double z) {
    if (x > y) {
        std::swap(x, y);
    }
    if (y > z) {
        std::swap(y, z);
    }
    if (x > y) {
        std::swap(x, y);
    }
    return {x, y, z};
}

inline double cube(double x) { return x * x * x; }

// The volume for 0 <= a <= 1/2 and m1 <= m2 <= m3.
double lower_half(double a, const std::array<double, 3>& m) {
    const double m12 = m[0] + m[1];
    if (a < m[0]) {
        return cube(a) / (6.0 * m[0] * m[1] * m[2]);
    }
    const bool in_wedge = a < m[1];
    if (!in_wedge && a >= m12) {
        return (a - 0.5 * m12) / m[2];
    }
    const double wedge = (3.0 * a * (a - m[0]) + m[0] * m[0]) / (6.0 * m[1] * m[2]);
    if (in_wedge) {
        return wedge;
    }
    return wedge - (cube(a - m[1]) + cube(std::max(a - m[2], 0.0))) / (6.0 * m[0] * m[1] * m[2]);
}

// Share of the cube below the plane m . x = offset. The parts of m are not negative, their sum is 1.
double liquid_below_plane(double x, double y, double z, double offset) {
    const std::array<double, 3> m = sorted(x, y, z);
    const double a = std::clamp(offset, 0.0, 1.0);
    const double volume = lower_half(std::min(a, 1.0 - a), m);
    return a > 0.5 ? 1.0 - volume : volume;
}

// The offset of the plane with the share `fill` below it.
double plane_offset(double x, double y, double z, double fill) {
    constexpr int most_steps = 60;  // halving alone needs about 53
    const std::array<double, 3> m = sorted(x, y, z);
    const double f = std::min(fill, 1.0 - fill);
    const double m12 = m[0] + m[1];
    const double at_m1 = m[0] * m[0] / (6.0 * m[1] * m[2]);
    const double at_m2 = (3.0 * m[1] * (m[1] - m[0]) + m[0] * m[0]) / (6.0 * m[1] * m[2]);
    double a = 0.0;
    if (f < at_m1) {
        a = std::cbrt(6.0 * m[0] * m[1] * m[2] * f);
    } else if (f < at_m2) {
        a = 0.5 * m[0] +
            std::sqrt(std::max(2.0 * m[1] * m[2] * f - m[0] * m[0] / 12.0, 0.0));
    } else {
        a = f * m[2] + 0.5 * m12;
        if (a < m12) {
            double low = m[1];
            double high = std::min(m12, 0.5);
            a = 0.5 * (low + high);
            for (int i = 0; i < most_steps; ++i) {
                const double error = lower_half(a, m) - f;
                (error > 0.0 ? high : low) = a;
                const double over = std::max(a - m[2], 0.0);
                const double slope = (2.0 * a - m[0]) / (2.0 * m[1] * m[2]) -
                                     ((a - m[1]) * (a - m[1]) + over * over) /
                                         (2.0 * m[0] * m[1] * m[2]);
                const double newton = a - error / slope;
                const double next = newton > low && newton < high ? newton : 0.5 * (low + high);
                const bool there = std::abs(next - a) <= std::numeric_limits<double>::epsilon();
                a = next;
                if (there) {
                    break;
                }
            }
        }
    }
    return fill > 0.5 ? 1.0 - a : a;
}

// Puts the lists of the blocks behind each other.
template <typename T>
void join(ThreadTeam& team, const std::vector<std::vector<T>>& parts, std::vector<T>& all) {
    std::vector<std::size_t> first(parts.size() + 1, 0);
    for (std::size_t block = 0; block < parts.size(); ++block) {
        first[block + 1] = first[block] + parts[block].size();
    }
    all.resize(first.back());
    team.run(parts.size(), [&](std::size_t block) {
        std::copy(parts[block].begin(), parts[block].end(),
                  all.begin() + static_cast<std::ptrdiff_t>(first[block]));
    });
}

double total(const std::vector<double>& values) {
    double sum = 0.0;
    for (const double value : values) {
        sum += value;
    }
    return sum;
}

std::array<std::size_t, 3> padded(const std::array<std::size_t, 3>& shape) {
    const std::size_t most = PressureSystem::kNone / 8;  // six neighbors of each fit too
    std::size_t cells = 1;
    std::array<std::size_t, 3> result{};
    for (std::size_t a = 0; a < 3; ++a) {
        if (shape[a] == 0 || shape[a] > most || (shape[a] + 2 * kLayers) > most / cells) {
            throw std::invalid_argument("the grid must have from 1 to " + std::to_string(most) +
                                        " cells, with two layers around it");
        }
        result[a] = shape[a] + 2 * kLayers;
        cells *= result[a];
    }
    return result;
}

}  // namespace

// ---- grid -------------------------------------------------------------------------------------

FillingFlow::FillingFlow(const FillingInput& input)
    : numbers_(input.numbers),
      inner_(input.shape),
      shape_(padded(input.shape)),
      dx_(input.voxel_m),
      g_(input.gravity),
      pull_(std::hypot(input.gravity[0], input.gravity[1], input.gravity[2])),
      inlet_velocity_(input.inlet_velocity),
      inlet_stop_time_s_(input.inlet_stop_time_s),
      system_(shape_) {
    const std::size_t cells = shape_[0] * shape_[1] * shape_[2];
    s_ = {static_cast<Index>(shape_[1] * shape_[2]), static_cast<Index>(shape_[2]), 1};
    flags_.assign(cells, 0);
    fill_.assign(cells, 0.0);
    std::size_t from = 0;
    for (std::size_t x = 0; x < inner_[0]; ++x) {
        for (std::size_t y = 0; y < inner_[1]; ++y) {
            std::size_t c = ((x + kLayers) * shape_[1] + y + kLayers) * shape_[2] + kLayers;
            for (std::size_t z = 0; z < inner_[2]; ++z, ++c, ++from) {
                if (input.open[from] != 0) {
                    flags_[c] = kOpen;
                    fill_[c] = input.fill[from];
                } else if (input.inlet[from] != 0) {
                    flags_[c] = kInlet;
                }
            }
        }
    }
    for (Index c = s_[0]; c < cells; ++c) {
        if (is_fluid(c) || is_fluid(c - s_[0]) || is_fluid(c - s_[1]) || is_fluid(c - s_[2])) {
            places_.push_back(c);
        }
    }
    for (std::uint8_t& flags : flags_) {
        flags = static_cast<std::uint8_t>(flags | kBlocked * 7U);
    }
    for (std::vector<double>& u : u_) {
        u.assign(cells, 0.0);
    }
    pressure_.assign(cells, 0.0);
    flux_.assign(cells, 0.0);
    known_.assign(cells, 0);
    solved_.assign(cells, 0);
    mark_.assign(cells, 0);
    filled_.assign(cells, 0);
    plane_number_.assign(cells, PressureSystem::kNone);

    // The regions of connected open cells that an inlet feeds.
    std::vector<std::vector<Run>> parts(1);
    for (const Index c : places_) {
        if (is_open(c)) {
            if (!parts[0].empty() && parts[0].back().end == c) {
                ++parts[0].back().end;
            } else {
                parts[0].push_back({c, c + 1, 0});
            }
        }
    }
    Index regions = 0;
    const std::vector<Run> runs = connect(parts, s_, regions);
    std::vector<Index> fed(regions, PressureSystem::kNone);
    Index count = 0;
    for (const Index c : places_) {
        for (std::size_t a = 0; a < 3; ++a) {
            const Index low = c - s_[a];
            for (const double sign : {1.0, -1.0}) {
                const Index open = sign > 0.0 ? c : low;
                if (!is_open(open) || (flags_[sign > 0.0 ? low : c] & kInlet) == 0) {
                    continue;
                }
                const auto run = std::upper_bound(
                    runs.begin(), runs.end(), open,
                    [](Index cell, const Run& other) { return cell < other.end; });
                if (fed[run->region] == PressureSystem::kNone) {
                    fed[run->region] = count++;
                }
                feeds_.push_back({open, c, a, sign, fed[run->region]});
            }
        }
    }
    shut_.assign(count, 0);
    region_cells_.assign(count, 0.0);
    for (const Run& run : runs) {
        if (fed[run.region] != PressureSystem::kNone) {
            open_runs_.push_back({run.begin, run.end, fed[run.region]});
            region_cells_[fed[run.region]] += static_cast<double>(run.end - run.begin);
        }
    }
    if (inlet_stop_time_s_ <= 0.0) {
        std::fill(shut_.begin(), shut_.end(), std::uint8_t{1});
    }
    set_faces();
    ThreadTeam alone(1);
    find_band(alone);
    extrapolate(alone);
}

// Joins runs of cells that touch. `parts` holds the runs in ascending order, cut anywhere.
std::vector<FillingFlow::Run> FillingFlow::connect(std::vector<std::vector<Run>>& parts,
                                                   const std::array<Index, 3>& steps,
                                                   Index& regions) {
    std::vector<Run> runs;
    for (const std::vector<Run>& part : parts) {
        for (const Run& run : part) {
            if (!runs.empty() && runs.back().end == run.begin) {
                runs.back().end = run.end;
            } else {
                runs.push_back(run);
            }
        }
    }
    std::vector<Index> parent(runs.size());
    std::iota(parent.begin(), parent.end(), Index{0});
    const auto root = [&](Index i) {
        while (parent[i] != i) {
            parent[i] = parent[parent[i]];
            i = parent[i];
        }
        return i;
    };
    // Along z the runs are whole: solid cells lie between them.
    for (const Index shift : {steps[0], steps[1]}) {
        std::size_t other = 0;
        for (std::size_t i = 0; i < runs.size(); ++i) {
            while (runs[other].end + shift <= runs[i].begin) {
                ++other;
            }
            for (std::size_t j = other; j < i && runs[j].begin + shift < runs[i].end; ++j) {
                const Index p = root(static_cast<Index>(i));
                const Index q = root(static_cast<Index>(j));
                parent[std::max(p, q)] = std::min(p, q);
            }
        }
    }
    regions = 0;
    for (std::size_t i = 0; i < runs.size(); ++i) {
        const Index r = root(static_cast<Index>(i));
        runs[i].region = r == i ? regions++ : runs[r].region;
    }
    return runs;
}

void FillingFlow::set_faces() {
    for (const Index c : places_) {
        unsigned flags = flags_[c] & (kOpen | kInlet);
        for (std::size_t a = 0; a < 3; ++a) {
            const Index low = c - s_[a];
            if (is_open(c) && is_open(low)) {
                flags |= kDynamic << a;
            } else if (((flags_[c] | flags_[low]) & kInlet) != 0) {
                u_[a][c] = inlet_velocity_[a];
            } else {
                flags |= kBlocked << a;
                u_[a][c] = 0.0;
            }
        }
        flags_[c] = static_cast<std::uint8_t>(flags);
    }
    inlet_open_ = false;
    for (const Feed& feed : feeds_) {
        if (shut_[feed.region] != 0) {
            flags_[feed.face] =
                static_cast<std::uint8_t>(flags_[feed.face] | (kBlocked << feed.axis));
            u_[feed.axis][feed.face] = 0.0;
        } else {
            inlet_open_ = true;
        }
    }
    for (const Index c : places_) {
        if ((flags_[c] & kInlet) != 0) {
            fill_[c] = 1.0;
        }
    }
}

void FillingFlow::shut_regions(const std::vector<std::uint8_t>& which) {
    for (std::size_t region = 0; region < shut_.size(); ++region) {
        shut_[region] = static_cast<std::uint8_t>(shut_[region] | which[region]);
    }
    set_faces();
}

// Lists the cells near the liquid: all that a step can change, and those of the last step, whose
// values have to go back to 0.
void FillingFlow::find_band(ThreadTeam& team) {
    const auto look = [&](Index c) {
        return std::atomic_ref<std::uint8_t>(mark_[c]).load(std::memory_order_relaxed);
    };
    const auto put = [&](Index c, std::uint8_t value) {
        std::atomic_ref<std::uint8_t>(mark_[c]).store(value, std::memory_order_relaxed);
    };
    for_items(team, places_.size(), [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = places_[j];
            const std::uint8_t before = mark_[c];
            mark_[c] = fill_[c] > 0.0                                 ? std::uint8_t{1}
                       : before != 0 && before != kOnlyBefore ? kOnlyBefore
                                                                      : std::uint8_t{0};
        }
    });
    // The velocities reach extrapolated_layers + 1 faces from the liquid, and it moves by one more.
    const std::int64_t last = numbers_.extrapolated_layers + 3;
    for (std::int64_t layer = 2; layer <= last; ++layer) {
        for_items(team, places_.size(), [&](std::size_t, std::size_t begin, std::size_t end) {
            for (std::size_t j = begin; j < end; ++j) {
                const Index c = places_[j];
                const std::uint8_t now = look(c);
                if (now != 0 && now != kOnlyBefore) {
                    continue;
                }
                for (const Index s : s_) {
                    // Another thread may just have put `layer` there: that does not count.
                    if (look(c - s) == layer - 1 || look(c + s) == layer - 1) {
                        put(c, static_cast<std::uint8_t>(layer));
                        break;
                    }
                }
            }
        });
    }
    std::vector<std::vector<Index>> parts(block_count(places_.size()));
    for_items(team, places_.size(), [&](std::size_t block, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            if (mark_[places_[j]] != 0) {
                parts[block].push_back(places_[j]);
            }
        }
    });
    join(team, parts, band_);
}

// ---- length of a step -------------------------------------------------------------------------

// The largest sum of the speeds into or out of a cell that holds or may get liquid.
double FillingFlow::throughflow(ThreadTeam& team) const {
    std::vector<double> most(block_count(band_.size()), 0.0);
    in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            if (!is_open(c)) {
                continue;
            }
            bool near = fill_[c] > 0.0;  // 1 in an inlet
            double into = 0.0;
            double out = 0.0;
            for (std::size_t a = 0; a < 3; ++a) {
                near = near || fill_[c - s_[a]] > 0.0 || fill_[c + s_[a]] > 0.0;
                const double low = u_[a][c];
                const double high = u_[a][c + s_[a]];
                into += std::max(low, 0.0) + std::max(-high, 0.0);
                out += std::max(-low, 0.0) + std::max(high, 0.0);
            }
            if (near) {
                most[block] = std::max({most[block], into, out});
            }
        }
    });
    return most.empty() ? 0.0 : *std::max_element(most.begin(), most.end());
}

double FillingFlow::step_limit(ThreadTeam& team) const {
    double speed = throughflow(team);
    if (inlet_open_) {
        speed = std::max(speed, std::abs(inlet_velocity_[0]) + std::abs(inlet_velocity_[1]) +
                                    std::abs(inlet_velocity_[2]));
    }
    const double way = numbers_.courant_number * dx_;
    double limit = std::numeric_limits<double>::infinity();
    if (speed > 0.0 || pull_ > 0.0) {
        limit = 2.0 * way / (speed + std::sqrt(speed * speed + 4.0 * pull_ * way));
    }
    if (pull_ > 0.0) {
        limit = std::min(limit, numbers_.wave_step_factor * std::sqrt(dx_ / pull_));
    }
    return limit;
}

// The time in which an inlet fills its region. Closes the inlets of full regions.
double FillingFlow::time_until_full(ThreadTeam& team) {
    const std::size_t regions = shut_.size();
    std::vector<double> room;
    if (inlet_open_) {
        std::vector<double> parts(block_count(open_runs_.size()) * regions, 0.0);
        for_items(team, open_runs_.size(),
                  [&](std::size_t block, std::size_t begin, std::size_t end) {
                      for (std::size_t i = begin; i < end; ++i) {
                          const Run& run = open_runs_[i];
                          double sum = 0.0;
                          for (Index c = run.begin; c < run.end; ++c) {
                              sum += 1.0 - fill_[c];
                          }
                          parts[block * regions + run.region] += sum;
                      }
                  });
        room.assign(regions, 0.0);
        for (std::size_t i = 0; i < parts.size(); ++i) {
            room[i % regions] += parts[i];
        }
    }
    while (inlet_open_) {
        std::vector<double> inflow(regions, 0.0);
        for (const Feed& feed : feeds_) {
            if (shut_[feed.region] == 0) {
                inflow[feed.region] += feed.sign * inlet_velocity_[feed.axis] / dx_;
            }
        }
        std::vector<std::uint8_t> full(regions, 0);
        bool any = false;
        double time = std::numeric_limits<double>::infinity();
        for (std::size_t region = 0; region < regions; ++region) {
            if (inflow[region] > 0.0) {
                if (room[region] <= numbers_.full_region_room * region_cells_[region]) {
                    full[region] = 1;
                    any = true;
                }
                time = std::min(time, room[region] / inflow[region]);
            }
        }
        if (!any) {
            return time;
        }
        shut_regions(full);
        extrapolate(team);
        if (!inlet_open_) {
            full_time_s_ = time_s_;
        }
    }
    return std::numeric_limits<double>::infinity();
}

// ---- time -------------------------------------------------------------------------------------

bool FillingFlow::advance(double time_s, std::int64_t max_steps, std::int64_t threads) {
    if (!std::isfinite(time_s) || time_s < time_s_) {
        throw std::invalid_argument("time_s must be from " + std::to_string(time_s_) +
                                    " on and finite, not " + std::to_string(time_s));
    }
    if (max_steps < 1) {
        throw std::invalid_argument("max_steps must be at least 1, not " +
                                    std::to_string(max_steps));
    }
    ThreadTeam team(checked_threads(threads));
    for (std::int64_t made = 0; time_s_ < time_s; ++made) {
        if (made == max_steps) {
            return false;
        }
        find_band(team);
        double room_s = time_until_full(team);
        if (inlet_open_ && time_s_ >= inlet_stop_time_s_) {
            shut_regions(std::vector<std::uint8_t>(shut_.size(), 1));
            extrapolate(team);
            room_s = std::numeric_limits<double>::infinity();
        }
        double goal = std::min(time_s, time_s_ + room_s);
        if (inlet_open_) {
            goal = std::min(goal, inlet_stop_time_s_);
        }
        const double left = goal - time_s_;
        double length = step_limit(team);
        if (length >= left) {
            length = left;
        } else if (2.0 * length > left) {
            length = 0.5 * left;  // two equal steps instead of a long and a tiny one
        }
        step(team, length);
        time_s_ = length == left ? goal : time_s_ + length;
    }
    return true;
}

void FillingFlow::step(ThreadTeam& team, double step_s) {
    const double kick_s = 0.5 * (last_step_s_ + step_s);
    add_gravity_and_advection(team, kick_s);
    project(team, kick_s, step_s);
    extrapolate(team);
    move_metal(team, step_s);
    last_step_s_ = step_s;
    ++steps_;
}

// ---- momentum ---------------------------------------------------------------------------------

void FillingFlow::add_gravity_and_advection(ThreadTeam& team, double kick_s) {
    const double c0 = kick_s / dx_;
    changed_.resize(3 * band_.size());
    // What the liquid at the face c sees `cells` faces further along d, one face after the other.
    const auto beside = [&](std::size_t a, std::size_t d, Index c, bool thin, int sign,
                            double before, Index cells) {
        const Index place = sign > 0 ? c + cells * s_[d] : c - cells * s_[d];
        if (is_known(a, place)) {
            return u_[a][place];
        }
        const bool still =
            is_blocked(a, place) &&
            (d == a || (thin && (is_open(place) || is_open(place - s_[a]))));
        return still ? 0.0 : before;
    };
    const auto speed_through = [&](std::size_t a, std::size_t d, Index c) {
        double sum = 0.0;
        double count = 0.0;
        for (const Index place : {c, c - s_[a]}) {
            if (is_known(d, place) || is_blocked(d, place)) {
                sum += u_[d][place];
                count += 1.0;
            }
        }
        return sum / std::max(count, 1.0);
    };
    const auto metal = [&](std::size_t a, Index c) { return fill_[c] + fill_[c - s_[a]]; };
    in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            for (std::size_t a = 0; a < 3; ++a) {
                const double v = u_[a][c];
                changed_[3 * j + a] = v;
                if (!is_dynamic(a, c) || !(fill_[c] > 0.0 || fill_[c - s_[a]] > 0.0)) {
                    continue;
                }
                const bool thin = solved_[c] == 0 && solved_[c - s_[a]] == 0;
                const double here = metal(a, c);
                double rate = 0.0;
                double gained = 0.0;
                double mixed = 1.0;
                for (std::size_t d = 0; d < 3; ++d) {
                    const double down = beside(a, d, c, thin, -1, v, 1);
                    const double up = beside(a, d, c, thin, 1, v, 1);
                    double low = 0.0;
                    double high = 0.0;
                    if (d == a) {
                        low = 0.5 * (v + down);
                        high = 0.5 * (v + up);
                    } else {
                        low = speed_through(a, d, c);
                        high = speed_through(a, d, c + s_[d]);
                    }
                    if (thin) {
                        double share =
                            c0 * std::max(low, 0.0) * (metal(a, c - s_[d]) / here);
                        gained += share * (down - v);
                        mixed += share;
                        share = c0 * std::max(-high, 0.0) * (metal(a, c + s_[d]) / here);
                        gained += share * (up - v);
                        mixed += share;
                        continue;
                    }
                    // The value on a side comes from upstream, at the middle of the way that
                    // passes the side in this step.
                    const double own = limited(up - v, v - down);
                    double at_high = 0.0;
                    double at_low = 0.0;
                    if (high > 0.0) {
                        at_high = 0.5 * (1.0 - high * c0) * own;
                    } else {
                        const double up2 = beside(a, d, c, thin, 1, up, 2);
                        at_high =
                            up - 0.5 * (1.0 + high * c0) * limited(up2 - up, up - v) - v;
                    }
                    if (low > 0.0) {
                        const double down2 = beside(a, d, c, thin, -1, down, 2);
                        at_low = down +
                                 0.5 * (1.0 - low * c0) * limited(v - down, down - down2) - v;
                    } else {
                        at_low = -0.5 * (1.0 + low * c0) * own;
                    }
                    rate += high * at_high - low * at_low;
                }
                const double change = thin ? gained / mixed : -c0 * rate;
                changed_[3 * j + a] = v + change + kick_s * g_[a];
            }
        }
    });
    in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            for (std::size_t a = 0; a < 3; ++a) {
                u_[a][band_[j]] = changed_[3 * j + a];
            }
        }
    });
}

// ---- surface ----------------------------------------------------------------------------------

// The fill that a solid cell at the offset repeats, so that liquid meets the wall squarely.
double FillingFlow::beside_wall(Index c, const std::array<int, 3>& offset) const {
    std::array<Index, 3> parts{};
    std::size_t count = 0;
    for (std::size_t a = 0; a < 3; ++a) {
        if (offset[a] != 0) {
            parts[count++] = static_cast<Index>(offset[a]) * s_[a];  // modulo 2^32, as below
        }
    }
    const auto mean = [&](bool pairs, double otherwise) {
        const Index all = parts[0] + parts[1] + parts[2];
        double sum = 0.0;
        double found = 0.0;
        for (std::size_t i = 0; i < count; ++i) {
            const Index place = c + (pairs ? all - parts[i] : parts[i]);
            if (is_fluid(place)) {
                sum += fill_[place];
                found += 1.0;
            }
        }
        return found > 0.0 ? sum / found : otherwise;
    };
    return mean(true, mean(false, fill_[c]));
}

// From the liquid to the air, scaled so that the sizes of the parts add up to 1.
FillingFlow::Vector FillingFlow::normal_of(Index c, bool& exists) const {
    Vector e{};
    for (int x = -1; x <= 1; ++x) {
        for (int y = -1; y <= 1; ++y) {
            for (int z = -1; z <= 1; ++z) {
                if (x == 0 && y == 0 && z == 0) {
                    continue;
                }
                const Index there = c + static_cast<Index>(x) * s_[0] +
                                    static_cast<Index>(y) * s_[1] + static_cast<Index>(z);
                const double f = is_fluid(there) ? fill_[there] : beside_wall(c, {x, y, z});
                const double wx = 2 - std::abs(x);
                const double wy = 2 - std::abs(y);
                const double wz = 2 - std::abs(z);
                e[0] -= x * wy * wz * f;
                e[1] -= y * wx * wz * f;
                e[2] -= z * wx * wy * f;
            }
        }
    }
    const double size = std::abs(e[0]) + std::abs(e[1]) + std::abs(e[2]);
    exists = size > kNormalSize;
    if (exists) {
        for (double& part : e) {
            part /= size;
        }
    }
    return e;
}

void FillingFlow::find_planes(ThreadTeam& team) {
    for_items(team, plane_cells_.size(), [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            plane_number_[plane_cells_[i]] = PressureSystem::kNone;
        }
    });
    std::vector<std::vector<Index>> cells(block_count(band_.size()));
    std::vector<std::vector<Plane>> planes(cells.size());
    in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            const double f = fill_[c];
            if (!is_open(c) || !(f > numbers_.almost_empty) || !(f < numbers_.almost_full)) {
                continue;
            }
            bool exists = false;
            const Vector e = normal_of(c, exists);
            if (!exists) {
                continue;
            }
            const double length = std::sqrt(e[0] * e[0] + e[1] * e[1] + e[2] * e[2]);
            const Vector k{std::abs(e[0]), std::abs(e[1]), std::abs(e[2])};
            std::size_t main = 0;
            for (const std::size_t a : {std::size_t{1}, std::size_t{2}}) {
                if (k[a] > k[main]) {
                    main = a;
                }
            }
            const Index toward = e[main] > 0.0 ? c + s_[main] : c - s_[main];
            cells[block].push_back(c);
            planes[block].push_back({{e[0] / length, e[1] / length, e[2] / length},
                                     (plane_offset(k[0], k[1], k[2], f) - 0.5) / length,
                                     !is_fluid(toward) && f < numbers_.capped_fill});
        }
    });
    join(team, cells, plane_cells_);
    join(team, planes, planes_);
    for_items(team, plane_cells_.size(), [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            plane_number_[plane_cells_[i]] = static_cast<Index>(i);
        }
    });
}

// Depth of the center of a cell below the surface, in voxels.
double FillingFlow::depth(Index c) const {
    if (plane_number_[c] != PressureSystem::kNone) {
        return planes_[plane_number_[c]].depth;
    }
    // A cell without a plane: the weighted mean of the planes around it, carried on.
    double sum = 0.0;
    double weights = 0.0;
    for (int x = -1; x <= 1; ++x) {
        for (int y = -1; y <= 1; ++y) {
            for (int z = -1; z <= 1; ++z) {
                const Index there = c + static_cast<Index>(x) * s_[0] +
                                    static_cast<Index>(y) * s_[1] + static_cast<Index>(z);
                if (there == c || plane_number_[there] == PressureSystem::kNone) {
                    continue;
                }
                const Plane& plane = planes_[plane_number_[there]];
                const double steps = std::abs(x) + std::abs(y) + std::abs(z);
                const double weight = 1.0 / (steps * steps);
                sum += weight * (plane.depth + x * plane.normal[0] + y * plane.normal[1] +
                                 z * plane.normal[2]);
                weights += weight;
            }
        }
    }
    const bool liquid = fill_[c] > numbers_.solved_fill;
    const double carried = weights > 0.0 ? sum / weights : liquid ? 0.5 : -0.5;
    return liquid ? std::max(carried, 0.0) : std::min(carried, 0.0);
}

// ---- pressure ---------------------------------------------------------------------------------

// Share of a small void that closes, and of an excess that leaves its cell, in a step.
double FillingFlow::closing_share(double step_s, double speed) const {
    double time_s = std::numeric_limits<double>::infinity();
    if (pull_ > 0.0) {
        time_s = std::sqrt(2.0 * dx_ / pull_);
    } else if (speed > 0.0) {
        time_s = dx_ / speed;
    }
    return std::min(1.0, step_s / time_s);
}

// Lets the pressure act, with every cell that gets full in this step taking no more.
void FillingFlow::project(ThreadTeam& team, double kick_s, double step_s) {
    find_planes(team);
    const double share = closing_share(step_s, pull_ > 0.0 ? 0.0 : throughflow(team));
    for (;;) {
        solve_pressure(team, kick_s, step_s, share);
        // Only the flow after the pressure says which cells without one get too full.
        std::vector<std::vector<Index>> found(block_count(band_.size()));
        in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
            for (std::size_t j = begin; j < end; ++j) {
                const Index c = band_[j];
                if (is_open(c) && solved_[c] == 0 &&
                    fill_[c] - net_outflow(c) * step_s / dx_ > 1.0) {
                    found[block].push_back(c);
                }
            }
        });
        bool any = false;
        for (const std::vector<Index>& cells : found) {
            for (const Index c : cells) {
                filled_[c] = 1;
                any = true;
            }
        }
        if (!any) {
            break;
        }
        any_filled_ = true;
        in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
            for (std::size_t j = begin; j < end; ++j) {
                for (std::size_t a = 0; a < 3; ++a) {
                    u_[a][band_[j]] = changed_[3 * j + a];  // as before the pressure
                }
            }
        });
    }
    if (any_filled_) {
        for (const Index c : band_) {
            filled_[c] = 0;
        }
        any_filled_ = false;
    }
}

void FillingFlow::solve_pressure(ThreadTeam& team, double kick_s, double step_s, double share) {
    in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            const Index plane = plane_number_[c];
            const bool capped = plane != PressureSystem::kNone && planes_[plane].capped;
            const bool solved = is_open(c) && ((fill_[c] > numbers_.solved_fill && !capped) ||
                                               filled_[c] != 0);
            solved_[c] = solved ? 1 : 0;
            if (!solved) {
                pressure_[c] = 0.0;
            }
        }
    });
    system_.number_cells(team, band_, solved_);
    PressureSystem::Level& level = system_.finest();
    if (level.count == 0) {
        return;
    }
    find_air_faces(team);
    goal_.resize(level.count);
    for_items(team, level.count, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            const Index c = level.cell[i];
            const double over = fill_[c] - 1.0;
            goal_[i] = 0.0;
            if (filled_[c] != 0) {
                goal_[i] = over;
            } else if (over > 0.0) {
                goal_[i] = over * share;
            } else if (over < 0.0) {
                // Liquid without any emptier cell around it: a small void that closes.
                bool enclosed = true;
                for (const Index s : s_) {
                    for (const Index there : {c - s, c + s}) {
                        enclosed = enclosed &&
                                   (!is_open(there) || fill_[there] > numbers_.solved_fill);
                    }
                }
                goal_[i] = enclosed ? over * share : 0.0;
            }
        }
    });
    balance_closed_regions(team, step_s, share);
    solution_.resize(level.count + 1);
    for_items(team, level.count, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            const Index c = level.cell[i];
            level.b[i] = goal_[i] * dx_ / step_s - net_outflow(c);
            solution_[i] = pressure_[c] * kick_s / dx_;  // the first guess: the last pressure
        }
    });
    pressure_cycles_ += static_cast<std::int64_t>(
        system_.solve(team, solution_, numbers_.pressure_tolerance * dx_ / step_s));
    ++pressure_solutions_;
    std::vector<double> at_pin(pins_.size());
    for (std::size_t region = 0; region < pins_.size(); ++region) {
        at_pin[region] = solution_[level.number[pins_[region]]];
    }
    for (const Run& run : closed_runs_) {
        for (Index c = run.begin; c < run.end; ++c) {
            solution_[level.number[c]] -= at_pin[run.region];
        }
    }
    for_items(team, level.count, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            const Index c = level.cell[i];
            pressure_[c] = solution_[i] * dx_ / kick_s;
            for (std::size_t a = 0; a < 3; ++a) {
                const Index near = level.near[6 * i + 2 * a + 1];
                if (near != level.count) {
                    u_[a][c + s_[a]] += solution_[i] - solution_[near];
                }
            }
        }
    });
    team.run(air_faces_.size(), [&](std::size_t block) {
        for (const AirFace& face : air_faces_[block]) {
            u_[face.axis][face.face] += face.side * face.weight * solution_[face.unknown];
        }
    });
}

void FillingFlow::find_air_faces(ThreadTeam& team) {
    PressureSystem::Level& level = system_.finest();
    air_faces_.resize(block_count(level.count));
    for_items(team, level.count, [&](std::size_t block, std::size_t begin, std::size_t end) {
        std::vector<AirFace>& faces = air_faces_[block];
        faces.clear();
        for (std::size_t i = begin; i < end; ++i) {
            const Index c = level.cell[i];
            double diagonal = 0.0;
            double here = 0.0;
            bool measured = false;
            for (std::size_t a = 0; a < 3; ++a) {
                for (const int side : {-1, 1}) {
                    const Index there = side > 0 ? c + s_[a] : c - s_[a];
                    const Index face = side > 0 ? there : c;
                    Index& near = level.near[6 * i + 2 * a + (side > 0 ? 1U : 0U)];
                    near = static_cast<Index>(level.count);
                    if (!is_dynamic(a, face)) {
                        continue;
                    }
                    if (solved_[there] != 0) {
                        near = level.number[there];
                        diagonal += 1.0;
                        continue;
                    }
                    if (!measured) {
                        here = std::max(depth(c), numbers_.min_surface_distance);
                        measured = true;
                    }
                    const double beyond = depth(there);
                    const double distance =
                        beyond >= 0.0 && fill_[there] > numbers_.solved_fill
                            ? std::min(1.0 + beyond, numbers_.max_surface_distance)
                            : std::max(here / (here - beyond), numbers_.min_surface_distance);
                    faces.push_back({static_cast<Index>(i), face, there,
                                     static_cast<std::uint8_t>(a), static_cast<std::int8_t>(side),
                                     1.0 / distance});
                    diagonal += 1.0 / distance;
                }
            }
            level.diagonal[i] = diagonal > 0.0 ? diagonal : 1.0;  // a lone closed cell: b is 0
        }
    });
}

// Makes the goals of regions without a surface possible. Such a region can only take what flows
// in. Its voids share that, each by its size.
void FillingFlow::balance_closed_regions(ThreadTeam& team, double step_s, double share) {
    closed_runs_.clear();
    pins_.clear();
    const PressureSystem::Level& level = system_.finest();
    std::vector<std::vector<Run>> parts(block_count(band_.size()));
    in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
        std::vector<Run>& runs = parts[block];
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            if (solved_[c] != 0) {
                if (!runs.empty() && runs.back().end == c) {
                    ++runs.back().end;
                } else {
                    runs.push_back({c, c + 1, 0});
                }
            }
        }
    });
    Index regions = 0;
    const std::vector<Run> runs = connect(parts, s_, regions);
    const auto region_of = [&](Index cell) {
        return std::upper_bound(runs.begin(), runs.end(), cell,
                                [](Index c, const Run& run) { return c < run.end; })
            ->region;
    };
    std::vector<std::uint8_t> airy(regions, 0);
    std::size_t closed = regions;
    for (std::size_t block = 0; block < air_faces_.size() && closed > 0; ++block) {
        for (const AirFace& face : air_faces_[block]) {
            std::uint8_t& known = airy[region_of(level.cell[face.unknown])];
            if (known == 0) {
                known = 1;
                --closed;
            }
        }
    }
    if (closed == 0) {
        return;
    }
    struct Balance {
        double cells = 0.0;
        double voids = 0.0;
        double excess = 0.0;
        double inflow = 0.0;
        double height = -std::numeric_limits<double>::infinity();
        bool has_air = false;
    };
    std::vector<Index> number(regions, PressureSystem::kNone);
    for (const Run& run : runs) {
        if (airy[run.region] == 0) {
            if (number[run.region] == PressureSystem::kNone) {
                number[run.region] = static_cast<Index>(pins_.size());
                pins_.push_back(run.begin);
            }
            closed_runs_.push_back({run.begin, run.end, number[run.region]});
        }
    }
    std::vector<Balance> balances(pins_.size());
    const auto height = [&](Index c) {
        return -(g_[0] * static_cast<double>(c / s_[0]) +
                 g_[1] * static_cast<double>(c % s_[0] / s_[1]) +
                 g_[2] * static_cast<double>(c % s_[1]));
    };
    for (const Run& run : closed_runs_) {
        Balance& balance = balances[run.region];
        for (Index c = run.begin; c < run.end; ++c) {
            const double empty = std::max(1.0 - fill_[c], 0.0);
            balance.cells += 1.0;
            balance.voids += empty;
            balance.excess += std::max(fill_[c] - 1.0, 0.0) * share;
            // The pressure is 0 where air is: at the highest void, or at the top without any.
            const bool air = empty > 1.0 - numbers_.almost_full;
            if (air && !balance.has_air) {
                balance.has_air = true;
                balance.height = -std::numeric_limits<double>::infinity();
            }
            if (air == balance.has_air && height(c) > balance.height) {
                balance.height = height(c);
                pins_[run.region] = c;
            }
        }
    }
    for (const Feed& feed : feeds_) {
        if (shut_[feed.region] == 0 && solved_[feed.cell] != 0) {
            const Index region = number[region_of(feed.cell)];
            if (region != PressureSystem::kNone) {
                balances[region].inflow += feed.sign * inlet_velocity_[feed.axis] / dx_ * step_s;
            }
        }
    }
    for (const Run& run : closed_runs_) {
        const Balance& balance = balances[run.region];
        for (Index c = run.begin; c < run.end; ++c) {
            const double part = balance.voids > 0.0
                                    ? std::max(1.0 - fill_[c], 0.0) / balance.voids
                                    : 1.0 / balance.cells;
            goal_[level.number[c]] = std::max(fill_[c] - 1.0, 0.0) * share -
                                     part * (balance.excess + balance.inflow);
        }
    }
}

// ---- velocities around the liquid ---------------------------------------------------------------

// Keeps the calculated velocities and carries them on into the air around the liquid.
void FillingFlow::extrapolate(ThreadTeam& team) {
    // Before the first pressure, all liquid has the velocity it starts with.
    const bool at_rest = steps_ == 0 && system_.finest().count == 0;
    // Liquid too thin for a pressure flies on its own.
    const auto flies = [&](Index c) { return is_open(c) && fill_[c] > 0.0 && solved_[c] == 0; };
    std::vector<std::vector<std::array<Index, 2>>> unknown(block_count(band_.size()));
    in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            unsigned known = 0;
            for (std::size_t a = 0; a < 3; ++a) {
                const Index low = c - s_[a];
                if (!is_dynamic(a, c)) {
                    known |= is_blocked(a, c) ? 0U : 1U << a;
                    continue;
                }
                double& v = u_[a][c];
                if (solved_[c] != 0 || solved_[low] != 0 || flies(v > 0.0 ? low : c) ||
                    (at_rest && (fill_[c] > 0.0 || fill_[low] > 0.0))) {
                    known |= 1U << a;
                } else {
                    v = 0.0;
                    if (mark_[c] != kOnlyBefore) {
                        unknown[block].push_back({c, static_cast<Index>(a)});
                    }
                }
            }
            known_[c] = static_cast<std::uint8_t>(known);
        }
    });
    struct Value {
        Index cell;
        Index axis;
        double v;
    };
    std::vector<std::vector<Value>> values(unknown.size());
    for (std::int64_t layer = 0; layer < numbers_.extrapolated_layers; ++layer) {
        team.run(unknown.size(), [&](std::size_t block) {
            std::vector<std::array<Index, 2>>& faces = unknown[block];
            std::size_t kept = 0;
            values[block].clear();
            for (const std::array<Index, 2> face : faces) {
                const auto [c, a] = face;
                double sum = 0.0;
                double count = 0.0;
                for (const Index s : s_) {
                    for (const Index there : {c - s, c + s}) {
                        if (is_known(a, there)) {
                            sum += u_[a][there];
                            count += 1.0;
                        }
                    }
                }
                if (count > 0.0) {
                    values[block].push_back({c, a, sum / count});
                } else {
                    faces[kept++] = face;
                }
            }
            faces.resize(kept);
        });
        team.run(values.size(), [&](std::size_t block) {
            for (const Value& value : values[block]) {
                u_[value.axis][value.cell] = value.v;
                known_[value.cell] =
                    static_cast<std::uint8_t>(known_[value.cell] | (1U << value.axis));
            }
        });
    }
}

// ---- transport of the liquid --------------------------------------------------------------------

void FillingFlow::move_metal(ThreadTeam& team, double step_s) {
    const double share = throughflow(team) * step_s / dx_;
    const double parts =
        std::max(1.0, std::ceil(share / numbers_.max_transport_courant_number));
    const double c0 = step_s / parts / dx_;
    std::vector<std::uint8_t> dense(band_.size());
    for (std::int64_t part = 0; static_cast<double>(part) < parts; ++part) {
        in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
            for (std::size_t j = begin; j < end; ++j) {
                dense[j] = is_open(band_[j]) && fill_[band_[j]] > 0.5 ? 1 : 0;
            }
        });
        for (const std::size_t a :
             kSweeps[static_cast<std::size_t>(steps_ + part) % kSweeps.size()]) {
            find_flux(team, a, c0);
            in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
                for (std::size_t j = begin; j < end; ++j) {
                    const Index c = band_[j];
                    if (is_open(c)) {
                        const double stretch =
                            dense[j] != 0 ? (u_[a][c + s_[a]] - u_[a][c]) * c0 : 0.0;
                        fill_[c] += flux_[c] - flux_[c + s_[a]] + stretch;
                    }
                }
            });
            for (const Feed& feed : feeds_) {
                if (feed.axis == a) {
                    inflow_cells_ += feed.sign * flux_[feed.face];
                }
            }
        }
        in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
            for (std::size_t j = begin; j < end; ++j) {
                const Index c = band_[j];
                flux_[c] = 0.0;
                if (dense[j] != 0) {
                    fill_[c] -= net_outflow(c) * c0;
                }
            }
        });
        settle(team);
    }
}

// Liquid through the low faces along `a`, in cells, positive toward higher cells.
void FillingFlow::find_flux(ThreadTeam& team, std::size_t a, double c0) {
    in_band(team, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            const Index low = c - s_[a];
            const double way = u_[a][c] * c0;
            flux_[c] = 0.0;
            if (!(std::abs(way) >= numbers_.smallest_way) ||
                !((is_open(c) && is_fluid(low)) || (is_open(low) && is_fluid(c)))) {
                continue;
            }
            const Index donor = way > 0.0 ? low : c;
            if (fill_[donor] > 0.0) {
                const int side = way > 0.0 ? 1 : -1;
                flux_[c] = side * slab(donor, a, side, std::abs(way));
            }
        }
    });
}

// Liquid in the layer of the thickness `depth` at one side of a cell.
double FillingFlow::slab(Index c, std::size_t a, int side, double depth) const {
    const double f = fill_[c];
    if (f >= 1.0) {
        return depth;
    }
    double volume = f * depth;  // as if the liquid were spread evenly
    if (f < numbers_.almost_full) {
        const Index ahead = side > 0 ? c + s_[a] : c - s_[a];
        const Index behind = side > 0 ? c - s_[a] : c + s_[a];
        // Liquid that falls away from cells with a pressure is spread evenly in its cell.
        if (side * g_[a] > 0.0 && solved_[c] == 0 && solved_[ahead] == 0 &&
            solved_[behind] == 0) {
            if (fill_[behind] <= numbers_.rounding_fill && f < numbers_.drop_end_fill) {
                volume = f;
            }
        } else {
            bool exists = false;
            const Vector e = normal_of(c, exists);
            if (exists) {
                Vector k{std::abs(e[0]), std::abs(e[1]), std::abs(e[2])};
                double offset = plane_offset(k[0], k[1], k[2], f);
                if (e[a] * side > 0.0) {
                    offset -= k[a] * (1.0 - depth);
                }
                k[a] *= depth;
                const double size = k[0] + k[1] + k[2];
                if (size > 0.0) {
                    volume = depth * liquid_below_plane(k[0] / size, k[1] / size, k[2] / size,
                                                        offset / size);
                }
            }
        }
    }
    const double least = std::max(0.0, f - (1.0 - depth));
    const double most = std::max(std::min(f, depth), 0.0);
    return std::min(std::max(volume, least), most);
}

// Moves liquid above 1 to neighbors with room, and takes liquid below 0 from neighbors.
void FillingFlow::settle(ThreadTeam& team) {
    std::vector<double> rounded(block_count(band_.size()));
    std::vector<std::uint8_t> wrong(rounded.size());
    for (std::int64_t pass = 0; pass < numbers_.settle_passes; ++pass) {
        in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
            double sum = 0.0;
            bool any = false;
            for (std::size_t j = begin; j < end; ++j) {
                const Index c = band_[j];
                if (!is_open(c)) {
                    continue;
                }
                double& f = fill_[c];
                if (!std::isfinite(f)) {
                    throw std::runtime_error("the fill of a cell is not a finite number");
                }
                for (const double level : {0.0, 1.0}) {
                    if (std::abs(f - level) < numbers_.rounding_fill) {
                        sum += level - f;
                        f = level;
                    }
                }
                any = any || f > 1.0 || f < 0.0;
            }
            rounded[block] = sum;
            wrong[block] = any ? 1 : 0;
        });
        rounded_cells_ += total(rounded);
        if (std::find(wrong.begin(), wrong.end(), std::uint8_t{1}) == wrong.end()) {
            return;
        }
        const bool given = settle_once(team, 1.0);
        const bool taken = settle_once(team, -1.0);
        if (!given && !taken) {
            return;  // no neighbor can help
        }
    }
}

// All cells ask at once, and a cell that is asked for more than it has shares it out, so the result
// does not depend on an order of the cells. Returns whether anything moved.
bool FillingFlow::settle_once(ThreadTeam& team, double sign) {
    struct Change {
        Index cell;
        double value;
    };
    const double level = std::max(sign, 0.0);
    const auto room = [&](Index c) {
        return is_open(c) ? std::max(level - sign * fill_[c], 0.0) : 0.0;
    };
    // While this runs, flux_ holds the share of the room of its neighbors that a cell asks for.
    std::vector<double>& rate = flux_;
    const auto around = [&](Index c, const auto& value) {
        double sum = 0.0;
        for (const Index s : s_) {
            sum += value(c - s);
            sum += value(c + s);
        }
        return sum;
    };
    const auto rate_of = [&](Index c) { return rate[c]; };
    std::vector<std::vector<Change>> parts(block_count(band_.size()));
    in_band(team, [&](std::size_t block, std::size_t begin, std::size_t end) {
        for (std::size_t j = begin; j < end; ++j) {
            const Index c = band_[j];
            const double need = is_open(c) ? sign * fill_[c] - level : 0.0;
            if (need > 0.0) {
                const double offered = around(c, room);
                if (offered > 0.0) {
                    parts[block].push_back({c, std::min(need, offered) / offered});
                }
            }
        }
    });
    std::vector<Change> asking;
    join(team, parts, asking);
    if (asking.empty()) {
        return false;
    }
    for (const Change& cell : asking) {
        rate[cell.cell] = cell.value;
    }
    const auto moved_in = [&](Index c) {
        const double free = room(c);
        const double demand = free * around(c, rate_of);
        return demand > free ? free * (free / demand) : free;
    };
    std::vector<std::vector<Change>> changes(block_count(asking.size()));
    for_items(team, asking.size(), [&](std::size_t block, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            const Index c = asking[i].cell;
            double loss = 0.0;
            for (const Index s : s_) {
                for (const Index there : {c - s, c + s}) {
                    const double taken = moved_in(there);
                    if (taken > 0.0) {
                        loss += rate[c] * taken;
                        // The first cell that asks `there` writes down what it gets from all.
                        bool first = true;
                        double gain = 0.0;
                        bool seen = false;
                        for (const Index t : s_) {
                            for (const Index other : {there - t, there + t}) {
                                if (rate[other] > 0.0) {
                                    first = seen ? first : other == c;
                                    seen = true;
                                    gain += taken * rate[other];
                                }
                            }
                        }
                        if (first) {
                            changes[block].push_back({there, sign * gain});
                        }
                    }
                }
            }
            changes[block].push_back({c, -sign * loss});
        }
    });
    team.run(changes.size(), [&](std::size_t block) {
        for (const Change& change : changes[block]) {
            fill_[change.cell] += change.value;
        }
    });
    for (const Change& cell : asking) {
        rate[cell.cell] = 0.0;
    }
    return true;
}

// ---- results ------------------------------------------------------------------------------------

namespace {

// Calls work(cell of the inner grid, cell of the grid with its layers).
template <typename Work>
void for_inner_cells(const std::array<std::size_t, 3>& inner,
                     const std::array<std::size_t, 3>& shape, const Work& work) {
    std::size_t to = 0;
    for (std::size_t x = 0; x < inner[0]; ++x) {
        for (std::size_t y = 0; y < inner[1]; ++y) {
            std::size_t c = ((x + kLayers) * shape[1] + y + kLayers) * shape[2] + kLayers;
            for (std::size_t z = 0; z < inner[2]; ++z) {
                work(to++, static_cast<Index>(c++));
            }
        }
    }
}

}  // namespace

void FillingFlow::copy_fill(double* fill) const {
    for_inner_cells(inner_, shape_, [&](std::size_t to, Index c) {
        fill[to] = is_open(c) ? fill_[c] : 0.0;
    });
}

void FillingFlow::copy_velocity(double* velocity) const {
    for_inner_cells(inner_, shape_, [&](std::size_t to, Index c) {
        const bool wet = is_open(c) && fill_[c] > 0.0;
        for (std::size_t a = 0; a < 3; ++a) {
            velocity[3 * to + a] = wet ? 0.5 * (u_[a][c] + u_[a][c + s_[a]]) : 0.0;
        }
    });
}

void FillingFlow::copy_pressure_over_density(double* pressure) const {
    for_inner_cells(inner_, shape_,
                    [&](std::size_t to, Index c) { pressure[to] = pressure_[c]; });
}

std::size_t FillingFlow::bytes() const {
    std::size_t sum = system_.bytes();
    const auto add = [&](const auto& values) { sum += values.capacity() * sizeof(values[0]); };
    for (const std::vector<double>& u : u_) {
        add(u);
    }
    add(flags_);
    add(places_);
    add(open_runs_);
    add(fill_);
    add(pressure_);
    add(flux_);
    add(known_);
    add(solved_);
    add(mark_);
    add(filled_);
    add(band_);
    add(changed_);
    add(plane_number_);
    add(planes_);
    add(plane_cells_);
    add(goal_);
    add(solution_);
    return sum;
}

}  // namespace mrfoundry::native
