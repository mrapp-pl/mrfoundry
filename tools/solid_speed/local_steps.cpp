// Local time steps for the conduction step: the kernel behind local_steps.py, which derives the
// method. A prototype for the solver speed study, not part of mrf-native.
//
// A cell of level l takes steps of m = 2^l ticks. A face belongs to the finer of its two cells
// and is computed once in each of that cell's steps. Its heat goes to both cells:
//
//   own[c]   heat rate (W) through the faces whose other cell is not finer, and the outer faces;
//            it is constant during the step of c
//   acc[c]   sum over the finer faces of 2^(level of the face) * heat rate: heat per tick length.
//            Only runs of cells with a finer neighbor have it.
//   side[]   the present heat rate of each finer face, to know which part of acc has yet to pass.
//   H_new  = H + tick / V * (acc + m * own)
//
// The products with 2^l are exact, so both cells of a face get the same number. A face is computed
// for each of its two cells, by the same operations in the same order, so that a thread writes
// only to its own cells; this is also how the present step treats faces between two blocks. With
// all levels zero the operations are those of conduction_step.cpp, and so are the bits.
//
// The cells are held as runs: neighbors along z with one material, one level and the same kind of
// neighbor on each of the four sides. Within a run nothing depends on the cell but the numbers.

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <functional>
#include <limits>
#include <thread>
#include <vector>

namespace {

constexpr double kInfinity = std::numeric_limits<double>::infinity();
constexpr std::size_t kChunkCells = 4096;
constexpr int kMaxLevels = 16;

enum Interface : int { kHeld = 0, kLive = 1, kPredicted = 2 };

struct Material {
    std::vector<double> node_t, node_h, linear, curvature, k_t, k, k_slope;
    double lowest = 0.0, highest = 0.0;
};

struct Run {
    std::int64_t cell;     // the first one
    std::int32_t count;
    std::uint8_t material;
    std::uint8_t level;
    std::int16_t finer[6];  // level of a finer neighbor on this side, or -1
    double own_r[6];        // contact resistance to a neighbor that is not finer, or infinity
    double finer_r[6];      // the same for a finer neighbor
    std::int64_t acc = -1;  // offset into acc, or -1
    std::int64_t side[6] = {-1, -1, -1, -1, -1, -1};  // offsets into side_rate, or -1
    std::int32_t outer_begin = 0, outer_end = 0;
};

struct OuterFace {
    std::int64_t cell;
    double temperature, resistance;
};

struct Chunk {
    std::size_t begin, end;  // into a list of run numbers
    const std::vector<std::uint32_t>* runs;
    int kind;   // 0 own faces, 1 finer faces, 2 update, 3 temperature of an interface
    int level;  // of the cells (0, 2, 3) or of the faces (1)
};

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
    double total_ = 0.0, lost_ = 0.0;
};

std::size_t segment_of(const std::vector<double>& nodes, double at, std::size_t guess) noexcept {
    if (guess + 1 < nodes.size() && nodes[guess] <= at && at < nodes[guess + 1]) {
        return guess;
    }
    const auto after = std::upper_bound(nodes.begin(), nodes.end(), at);
    const auto segment = static_cast<std::size_t>(after - nodes.begin()) - 1;
    return std::min(segment, nodes.size() - 2);
}

double temperature_at(const Material& m, double enthalpy, std::size_t& segment) noexcept {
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

double conductivity_at(const Material& m, double at, std::size_t& segment) noexcept {
    if (at <= m.k_t.front()) {
        return m.k.front();
    }
    if (at >= m.k_t.back()) {
        return m.k.back();
    }
    segment = segment_of(m.k_t, at, segment);
    return m.k_slope[segment] * (at - m.k_t[segment]) + m.k[segment];
}

// Threads that sleep between two jobs.
class Pool {
public:
    explicit Pool(int threads) {
        for (int i = 1; i < threads; ++i) {
            workers_.emplace_back([this] {
                std::uint32_t seen = 0;
                while (true) {
                    epoch_.wait(seen);
                    seen = epoch_.load();
                    if (stop_) {
                        return;
                    }
                    job_();
                    if (left_.fetch_sub(1) == 1) {
                        left_.notify_one();
                    }
                }
            });
        }
    }
    ~Pool() {
        stop_ = true;
        epoch_.fetch_add(1);
        epoch_.notify_all();
        for (std::thread& worker : workers_) {
            worker.join();
        }
    }
    void operator()(const std::function<void()>& job) {
        if (workers_.empty()) {
            job();
            return;
        }
        job_ = job;
        left_ = static_cast<int>(workers_.size());
        epoch_.fetch_add(1);
        epoch_.notify_all();
        job();
        for (int left = left_.load(); left != 0; left = left_.load()) {
            left_.wait(left);
        }
    }

private:
    std::vector<std::thread> workers_;
    std::function<void()> job_;
    std::atomic<std::uint32_t> epoch_{0};
    std::atomic<int> left_{0};
    std::atomic<bool> stop_{false};
};

class LocalSteps {
public:
    LocalSteps(const std::int64_t* shape, const std::uint8_t* ids, const std::uint8_t* levels,
               double spacing, const double* contact, std::int64_t contact_size,
               int caller_level, int interface, int threads)
        : nx_(shape[0]), ny_(shape[1]), nz_(shape[2]), cells_(nx_ * ny_ * nz_),
          volume_(spacing * spacing * spacing), area_(volume_ / spacing), half_(spacing / 2.0),
          caller_level_(caller_level), interface_(interface), pool_(threads) {
        build_runs(ids, levels, contact, contact_size);
        enthalpy_.assign(cells_, 0.0);
        temperature_.assign(cells_, 0.0);
        half_resistance_.assign(cells_, 0.0);
        own_.assign(cells_, 0.0);
    }

    void add_material(int id, const double* node_t, const double* node_h, const double* linear,
                      const double* quadratic, std::int64_t nodes, double rounding,
                      const double* k_t, const double* k, std::int64_t points) {
        Material& m = materials_[static_cast<std::size_t>(id)];
        m.node_t.assign(node_t, node_t + nodes);
        m.node_h.assign(node_h, node_h + nodes);
        m.linear.assign(linear, linear + nodes - 1);
        for (std::int64_t i = 0; i + 1 < nodes; ++i) {
            m.curvature.push_back(quadratic[i] / linear[i]);
        }
        m.lowest = node_h[0] - rounding;
        m.highest = node_h[nodes - 1] + rounding;
        m.k_t.assign(k_t, k_t + points);
        m.k.assign(k, k + points);
        for (std::int64_t i = 0; i + 1 < points; ++i) {
            m.k_slope.push_back((k[i + 1] - k[i]) / (k_t[i + 1] - k_t[i]));
        }
    }

    // Faces sorted by cell, and for one cell in the order in which their heat is added.
    void set_outer(const std::int64_t* cell, const double* temperature, const double* resistance,
                   std::int64_t count) {
        for (std::int64_t i = 0; i < count; ++i) {
            outer_.push_back({cell[i], temperature[i], resistance[i]});
        }
        outer_rate_.assign(outer_.size(), 0.0);
        const auto first_from = [&](std::int64_t at) {
            const auto found = std::lower_bound(
                outer_.begin(), outer_.end(), at,
                [](const OuterFace& face, std::int64_t c) { return face.cell < c; });
            return static_cast<std::int32_t>(found - outer_.begin());
        };
        for (Run& run : runs_) {
            run.outer_begin = first_from(run.cell);
            run.outer_end = first_from(run.cell + run.count);
        }
    }

    void set_watched(const std::int64_t* cells, std::int64_t count) {
        for (std::int64_t i = 0; i < count; ++i) {
            const auto after = std::upper_bound(
                runs_.begin(), runs_.end(), cells[i],
                [](std::int64_t c, const Run& run) { return c < run.cell; });
            watched_.push_back({cells[i], static_cast<std::uint32_t>(after - runs_.begin() - 1)});
        }
    }

    // One step of the caller. `view`: 0 writes what changed in this step and the one before (the
    // caller swaps two states), 1 writes every cell as it is at the end of the step.
    // Returns false when an enthalpy left its table.
    bool advance(const double* old_h, const double* old_t, double* new_h, double* new_t,
                 double time_step, int view, double* heat) {
        const std::int64_t ticks = std::int64_t{1} << caller_level_;
        const double tick = time_step / static_cast<double>(ticks);
        if (!started_) {
            std::copy_n(old_h, cells_, enthalpy_.begin());
            std::copy_n(old_t, cells_, temperature_.begin());
            restart(tick);
        } else if (tick != tick_) {
            // Every cell to the present time; the partial steps obey the bounds as well.
            for_all_runs([&](const Run& run) { live(run, enthalpy_.data(), nullptr, true); });
            restart(tick);
        }
        double entered = 0.0;
        for (std::int64_t i = 0; i < ticks; ++i) {
            one_tick();
            entered += tick_ * outer_heat_rate();
        }
        *heat = entered;
        write(view, new_h, new_t);
        return !outside_.load();
    }

    // The whole state at the present time, with the heat that is still on its way.
    void complete(double* h, double* t) {
        for_all_runs([&](const Run& run) { live(run, h, t, false); });
    }

    // Per level: updates of cells, faces computed (twice for a face inside a level, as the code
    // does it), temperatures of interface cells found again, and the number of runs.
    void counts(std::int64_t* out) const {
        for (int level = 0; level < kMaxLevels; ++level) {
            out[4 * level] = updates_[level];
            out[4 * level + 1] = finer_faces_[level];
            out[4 * level + 2] = refreshed_[level];
            out[4 * level + 3] = 0;
        }
        for (const Run& run : runs_) {
            ++out[4 * run.level + 3];
        }
    }

private:
    void build_runs(const std::uint8_t* ids, const std::uint8_t* levels, const double* contact,
                    std::int64_t size) {
        const std::array<std::int64_t, 6> offset = {ny_ * nz_, -ny_ * nz_, nz_, -nz_, 1, -1};
        std::int64_t accumulators = 0, sides = 0;
        for (std::int64_t c = 0; c < cells_; ++c) {
            if (ids[c] == 0) {
                continue;
            }
            const std::int64_t x = c / (ny_ * nz_), y = c / nz_ % ny_, z = c % nz_;
            const std::array<bool, 6> has = {x + 1 < nx_, x > 0, y + 1 < ny_,
                                             y > 0,       z + 1 < nz_, z > 0};
            Run here{};
            here.cell = c;
            here.count = 1;
            here.material = ids[c];
            here.level = levels[c];
            for (int d = 0; d < 6; ++d) {
                here.finer[d] = -1;
                here.own_r[d] = here.finer_r[d] = kInfinity;
                const std::int64_t n = c + offset[d];
                if (!has[d] || ids[n] == 0) {
                    continue;
                }
                const double r = contact[ids[c] * size + ids[n]];
                if (levels[n] < levels[c]) {
                    here.finer[d] = levels[n];
                    here.finer_r[d] = r;
                } else {
                    here.own_r[d] = r;
                }
            }
            if (z > 0 && !runs_.empty()) {
                Run& last = runs_.back();
                bool same = last.cell + last.count == c && last.material == here.material &&
                            last.level == here.level &&
                            // A finer cell at an end concerns one cell only, not the whole run.
                            last.finer[4] < 0 && last.finer[5] < 0 && here.finer[4] < 0 &&
                            here.finer[5] < 0;
                for (int d = 0; d < 4; ++d) {
                    same = same && last.finer[d] == here.finer[d] &&
                           last.own_r[d] == here.own_r[d] && last.finer_r[d] == here.finer_r[d];
                }
                if (same) {
                    ++last.count;
                    last.finer[4] = here.finer[4];
                    last.own_r[4] = here.own_r[4];
                    last.finer_r[4] = here.finer_r[4];
                    continue;
                }
            }
            runs_.push_back(here);
        }
        for (std::uint32_t number = 0; number < runs_.size(); ++number) {
            Run& run = runs_[number];
            of_level_[run.level].push_back(number);
            top_level_ = std::max<int>(top_level_, run.level);
            int finest = kMaxLevels;
            for (int level = 0; level < run.level; ++level) {
                if (std::find(run.finer, run.finer + 6, level) != run.finer + 6) {
                    finer_of_[level].push_back(number);
                    finest = std::min(finest, level);
                }
            }
            if (finest < kMaxLevels) {
                run.acc = accumulators;
                accumulators += run.count;
                for (int d = 0; d < 6; ++d) {
                    if (run.finer[d] > 0) {  // a face of level 0 has nothing under way
                        run.side[d] = sides;
                        sides += d < 4 ? run.count : 1;
                    }
                }
                refresh_[finest].push_back(number);
            }
        }
        acc_.assign(static_cast<std::size_t>(accumulators), 0.0);
        side_rate_.assign(static_cast<std::size_t>(sides), 0.0);
        last_change_.assign(interface_ == kPredicted ? acc_.size() : 0, 0.0);
        for (int level = 0; level <= top_level_; ++level) {
            chunks_[0][level] = cut(of_level_[level], 0, level);
            chunks_[1][level] = cut(finer_of_[level], 1, level);
            chunks_[2][level] = cut(of_level_[level], 2, level);
            chunks_[3][level] = cut(refresh_[level], 3, level);
        }
    }

    std::vector<Chunk> cut(const std::vector<std::uint32_t>& runs, int kind, int level) const {
        std::vector<Chunk> chunks;
        std::size_t begin = 0, cells = 0;
        for (std::size_t i = 0; i < runs.size(); ++i) {
            cells += static_cast<std::size_t>(runs_[runs[i]].count);
            if (cells >= kChunkCells || i + 1 == runs.size()) {
                chunks.push_back({begin, i + 1, &runs, kind, level});
                begin = i + 1;
                cells = 0;
            }
        }
        return chunks;
    }

    template <typename Work>
    void for_all_runs(const Work& work) {
        std::atomic<std::size_t> next{0};
        pool_([&] {
            constexpr std::size_t kRuns = 256;
            for (std::size_t i = next.fetch_add(kRuns); i < runs_.size();
                 i = next.fetch_add(kRuns)) {
                for (std::size_t j = i; j < std::min(i + kRuns, runs_.size()); ++j) {
                    work(runs_[j]);
                }
            }
        });
    }

    void restart(double tick) {
        started_ = true;
        tick_ = tick;
        phase_ = 0;
        calls_ = 0;
        std::fill(acc_.begin(), acc_.end(), 0.0);
        for_all_runs([&](const Run& run) {
            const Material& m = materials_[run.material];
            std::size_t segment = 0;
            for (std::int64_t c = run.cell; c < run.cell + run.count; ++c) {
                half_resistance_[c] = half_ / conductivity_at(m, temperature_[c], segment);
            }
        });
    }

    void one_tick() {
        todo_.clear();
        for (int level = 0; level <= top_level_; ++level) {
            if (phase_ % (std::int64_t{1} << level) == 0) {
                add(chunks_[0][level]);
                add(chunks_[1][level]);
            }
        }
        work_off();
        ++phase_;
        todo_.clear();
        for (int level = 0; level <= top_level_; ++level) {
            if (phase_ % (std::int64_t{1} << level) == 0) {
                add(chunks_[2][level]);
                if (interface_ != kHeld) {
                    add(chunks_[3][level]);
                }
            }
        }
        work_off();
        phase_ %= std::int64_t{1} << top_level_;
    }

    void add(const std::vector<Chunk>& chunks) {
        todo_.insert(todo_.end(), chunks.begin(), chunks.end());
    }

    void work_off() {
        std::atomic<std::size_t> next{0};
        pool_([&] {
            std::array<std::int64_t, kMaxLevels> updates{}, faces{}, refreshed{};
            for (std::size_t i = next.fetch_add(1); i < todo_.size(); i = next.fetch_add(1)) {
                const Chunk& chunk = todo_[i];
                for (std::size_t j = chunk.begin; j < chunk.end; ++j) {
                    const Run& run = runs_[(*chunk.runs)[j]];
                    switch (chunk.kind) {
                        case 0:
                            own_faces(run);
                            break;
                        case 1:
                            faces[run.level] += finer_faces(run, chunk.level);
                            break;
                        case 2:
                            update(run);
                            updates[run.level] += run.count;
                            break;
                        default:
                            if (phase_ % (std::int64_t{1} << run.level) != 0) {
                                refresh(run);
                                refreshed[run.level] += run.count;
                            }
                    }
                }
            }
            for (int level = 0; level < kMaxLevels; ++level) {
                updates_[level] += updates[level];
                finer_faces_[level] += faces[level];
                refreshed_[level] += refreshed[level];
            }
        });
    }

    // Heat rate from the upper into the lower cell of a face.
    double through(std::int64_t lower, std::int64_t upper, double r) const noexcept {
        const double resistance = half_resistance_[lower] + r + half_resistance_[upper];
        return area_ / resistance * (temperature_[upper] - temperature_[lower]);
    }

    void own_faces(const Run& run) noexcept {
        const std::int64_t c = run.cell, n = run.count, dx = ny_ * nz_, dy = nz_;
        const double* t = temperature_.data() + c;
        const double* h = half_resistance_.data() + c;
        double* __restrict rate = own_.data() + c;
        // A side without a face of its own gets an infinite resistance and the cell itself.
        const auto side = [&](int d, std::int64_t offset) {
            return run.own_r[d] == kInfinity ? std::int64_t{0} : offset;
        };
        const std::int64_t xu = side(0, dx), xl = side(1, -dx), yu = side(2, dy), yl = side(3, -dy);
        const double rxu = run.own_r[0], rxl = run.own_r[1], ryu = run.own_r[2], ryl = run.own_r[3];
        const double area = area_;
        const double *txu = t + xu, *txl = t + xl, *tyu = t + yu, *tyl = t + yl;
        const double *hxu = h + xu, *hxl = h + xl, *hyu = h + yu, *hyl = h + yl;
        for (std::int64_t i = 0; i < n; ++i) {
            const double x_upper = area / (h[i] + rxu + hxu[i]) * (txu[i] - t[i]);
            const double x_lower = area / (hxl[i] + rxl + h[i]) * (t[i] - txl[i]);
            const double y_upper = area / (h[i] + ryu + hyu[i]) * (tyu[i] - t[i]);
            const double y_lower = area / (hyl[i] + ryl + h[i]) * (t[i] - tyl[i]);
            rate[i] = x_upper - x_lower + y_upper - y_lower;
        }
        // Along z: first all upper faces, then all lower ones, which is the order of each cell.
        constexpr std::int64_t kPiece = 256;
        double heat[kPiece];
        double below = run.own_r[5] == kInfinity ? 0.0 : through(c - 1, c, run.own_r[5]);
        for (std::int64_t begin = 0; begin < n; begin += kPiece) {
            const std::int64_t count = std::min(kPiece, n - begin);
            const std::int64_t inner = std::min(count, n - 1 - begin);
            const double *tz = t + begin, *hz = h + begin;
            double* __restrict rz = rate + begin;
            for (std::int64_t i = 0; i < inner; ++i) {
                heat[i] = area / (hz[i] + 0.0 + hz[i + 1]) * (tz[i + 1] - tz[i]);
            }
            if (inner < count) {
                heat[inner] =
                    run.own_r[4] == kInfinity ? 0.0 : through(c + n - 1, c + n, run.own_r[4]);
            }
            rz[0] = rz[0] + heat[0] - below;
            for (std::int64_t i = 1; i < count; ++i) {
                rz[i] = rz[i] + heat[i] - heat[i - 1];
            }
            below = heat[count - 1];
        }
        for (std::int32_t f = run.outer_begin; f < run.outer_end; ++f) {
            const OuterFace& face = outer_[f];
            const double q = area_ / (half_resistance_[face.cell] + face.resistance) *
                             (face.temperature - temperature_[face.cell]);
            own_[face.cell] += q;
            outer_rate_[f] = q;
        }
    }

    std::int64_t finer_faces(const Run& run, int level) noexcept {
        const std::array<std::int64_t, 6> offset = {ny_ * nz_, -ny_ * nz_, nz_, -nz_, 1, -1};
        const double ticks = static_cast<double>(std::int64_t{1} << level);
        double* __restrict acc = acc_.data() + run.acc;
        std::int64_t faces = 0;
        for (int d = 0; d < 6; ++d) {
            if (run.finer[d] != level) {
                continue;
            }
            const std::int64_t first = d == 4 ? run.count - 1 : 0;
            const std::int64_t end = d == 5 ? 1 : run.count;
            const double r = run.finer_r[d];
            for (std::int64_t i = first; i < end; ++i) {
                const std::int64_t c = run.cell + i, n = c + offset[d];
                const double q = d % 2 == 0 ? through(c, n, r) : -through(n, c, r);
                acc[i] += ticks * q;
                if (level > 0) {
                    side_rate_[run.side[d] + i - first] = q;
                }
            }
            faces += end - first;
        }
        return faces;
    }

    void update(const Run& run) noexcept {
        const double ticks = static_cast<double>(std::int64_t{1} << run.level);
        const double per_volume = tick_ / volume_;
        double* __restrict h = enthalpy_.data() + run.cell;
        const double* rate = own_.data() + run.cell;
        if (run.acc >= 0) {
            double* acc = acc_.data() + run.acc;
            if (interface_ == kPredicted) {
                for (std::int64_t i = 0; i < run.count; ++i) {
                    last_change_[run.acc + i] = per_volume * (acc[i] + ticks * rate[i]) / ticks;
                }
            }
            for (std::int64_t i = 0; i < run.count; ++i) {
                h[i] = h[i] + per_volume * (acc[i] + ticks * rate[i]);
                acc[i] = 0.0;
            }
        } else {
            for (std::int64_t i = 0; i < run.count; ++i) {
                h[i] = h[i] + per_volume * (ticks * rate[i]);
            }
        }
        const Material& m = materials_[run.material];
        std::size_t segment = 0, k_segment = 0;
        for (std::int64_t i = 0; i < run.count; ++i) {
            if (!(h[i] >= m.lowest && h[i] <= m.highest)) {
                outside_ = true;
            }
            set_temperature(m, run.cell + i, h[i], segment, k_segment);
        }
    }

    void set_temperature(const Material& m, std::int64_t c, double h, std::size_t& segment,
                         std::size_t& k_segment) noexcept {
        const double t = temperature_at(m, h, segment);
        temperature_[c] = t;
        half_resistance_[c] = half_ / conductivity_at(m, t, k_segment);
    }

    // The enthalpy as of now, `elapsed` ticks into the step of the run.
    double live_enthalpy(const Run& run, std::int64_t i, double elapsed) const noexcept {
        double acc = 0.0;
        if (run.acc >= 0) {
            acc = acc_[run.acc + i];
            for (int d = 0; d < 6; ++d) {
                if (run.side[d] < 0 || (d == 4 && i + 1 != run.count) || (d == 5 && i != 0)) {
                    continue;
                }
                const std::int64_t ticks = std::int64_t{1} << run.finer[d];
                const std::int64_t begun = phase_ % ticks;
                if (begun != 0) {
                    acc -= static_cast<double>(ticks - begun) *
                           side_rate_[run.side[d] + (d < 4 ? i : 0)];
                }
            }
        }
        return enthalpy_[run.cell + i] +
               tick_ / volume_ * (acc + elapsed * own_[run.cell + i]);
    }

    // The temperature that the finer neighbors of an interface cell see next.
    void refresh(const Run& run) noexcept {
        const double elapsed = static_cast<double>(phase_ % (std::int64_t{1} << run.level));
        const Material& m = materials_[run.material];
        std::size_t segment = 0, k_segment = 0;
        for (std::int64_t i = 0; i < run.count; ++i) {
            const double h = interface_ == kLive
                                 ? live_enthalpy(run, i, elapsed)
                                 : enthalpy_[run.cell + i] + elapsed * last_change_[run.acc + i];
            set_temperature(m, run.cell + i, h, segment, k_segment);
        }
    }

    // The run at the present time, written into the arrays h and t of the whole grid.
    void live(const Run& run, double* h, double* t, bool into_own) noexcept {
        const std::int64_t elapsed = phase_ % (std::int64_t{1} << run.level);
        t = into_own ? temperature_.data() : t;
        if (elapsed == 0) {
            if (!into_own) {
                std::copy_n(enthalpy_.data() + run.cell, run.count, h + run.cell);
                std::copy_n(temperature_.data() + run.cell, run.count, t + run.cell);
            }
            return;
        }
        std::size_t segment = 0;
        for (std::int64_t i = 0; i < run.count; ++i) {
            const double value = live_enthalpy(run, i, static_cast<double>(elapsed));
            h[run.cell + i] = value;
            t[run.cell + i] = temperature_at(materials_[run.material], value, segment);
        }
    }

    double outer_heat_rate() const {
        CompensatedSum total;
        for (std::size_t f = 0; f < outer_.size();) {
            const std::int64_t plane = outer_[f].cell / (ny_ * nz_);
            CompensatedSum of_plane;
            for (; f < outer_.size() && outer_[f].cell / (ny_ * nz_) == plane; ++f) {
                of_plane.add(outer_rate_[f]);
            }
            total.add(of_plane.value());
        }
        return total.value();
    }

    void write(int view, double* h, double* t) {
        const std::int64_t call = ++calls_;
        if (view == 1 || call <= 2) {
            complete(h, t);
        } else {
            for (int level = 0; level <= top_level_; ++level) {
                const std::int64_t every = std::int64_t{1} << std::max(level - caller_level_, 0);
                if (call % every > 1 && every > 1) {
                    continue;
                }
                for (const std::uint32_t number : of_level_[level]) {
                    const Run& run = runs_[number];
                    std::copy_n(enthalpy_.data() + run.cell, run.count, h + run.cell);
                    if (interface_ == kHeld || run.acc < 0 || call % every == 0) {
                        std::copy_n(temperature_.data() + run.cell, run.count, t + run.cell);
                        continue;
                    }
                    std::size_t segment = 0;  // temperature_ has moved on for the neighbors
                    for (std::int64_t c = run.cell; c < run.cell + run.count; ++c) {
                        t[c] = temperature_at(materials_[run.material], h[c], segment);
                    }
                }
            }
            for (const auto& [cell, number] : watched_) {
                const Run& run = runs_[number];
                const auto elapsed =
                    static_cast<double>(phase_ % (std::int64_t{1} << run.level));
                std::size_t segment = 0;
                h[cell] = live_enthalpy(run, cell - run.cell, elapsed);
                t[cell] = temperature_at(materials_[run.material], h[cell], segment);
            }
        }
    }

    std::int64_t nx_, ny_, nz_, cells_;
    double volume_, area_, half_;
    int caller_level_, interface_, top_level_ = 0;
    Pool pool_;
    std::array<Material, 256> materials_;
    std::vector<Run> runs_;
    std::array<std::vector<std::uint32_t>, kMaxLevels> of_level_, finer_of_, refresh_;
    std::array<std::array<std::vector<Chunk>, kMaxLevels>, 4> chunks_;
    std::vector<Chunk> todo_;
    std::vector<OuterFace> outer_;
    std::vector<double> outer_rate_;
    std::vector<std::pair<std::int64_t, std::uint32_t>> watched_;
    std::vector<double> enthalpy_, temperature_, half_resistance_, own_, acc_, side_rate_, last_change_;
    double tick_ = 0.0;
    std::int64_t phase_ = 0, calls_ = 0;
    bool started_ = false;
    std::atomic<bool> outside_{false};
    std::array<std::atomic<std::int64_t>, kMaxLevels> updates_{}, finer_faces_{}, refreshed_{};
};

}  // namespace

extern "C" {

LocalSteps* ls_new(const std::int64_t* shape, const std::uint8_t* ids, const std::uint8_t* levels,
                   double spacing, const double* contact, std::int64_t contact_size,
                   int caller_level, int interface, int threads) {
    return new LocalSteps(shape, ids, levels, spacing, contact, contact_size, caller_level,
                          interface, threads);
}

void ls_material(LocalSteps* self, int id, const double* node_t, const double* node_h,
                 const double* linear, const double* quadratic, std::int64_t nodes,
                 double rounding, const double* k_t, const double* k, std::int64_t points) {
    self->add_material(id, node_t, node_h, linear, quadratic, nodes, rounding, k_t, k, points);
}

void ls_outer(LocalSteps* self, const std::int64_t* cell, const double* temperature,
              const double* resistance, std::int64_t count) {
    self->set_outer(cell, temperature, resistance, count);
}

void ls_watch(LocalSteps* self, const std::int64_t* cells, std::int64_t count) {
    self->set_watched(cells, count);
}

int ls_advance(LocalSteps* self, const double* old_h, const double* old_t, double* new_h,
               double* new_t, double time_step, int view, double* heat) {
    return self->advance(old_h, old_t, new_h, new_t, time_step, view, heat) ? 1 : 0;
}

void ls_complete(LocalSteps* self, double* h, double* t) { self->complete(h, t); }

void ls_counts(LocalSteps* self, std::int64_t* out) { self->counts(out); }

void ls_free(LocalSteps* self) { delete self; }
}
