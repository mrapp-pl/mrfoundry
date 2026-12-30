// See basins.hpp.
//
// The two loops over neighbors go through the grid in slabs of planes, which the threads share. The steepest ascent
// is computed with the same operations as the NumPy version it replaced (kept in
// tests/test_basins.py), so that two slopes are equal here exactly when they were equal there. The
// passes need no arithmetic, only comparisons.

#include "basins.hpp"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

#include "parallel_blocks.hpp"

namespace mrfoundry::native {

namespace {

// Planes of one slab. A choice for speed: it does not change a result.
constexpr std::size_t kSlabPlanes = 8;
// A list of passes is made shorter when it has this many entries, or twice what was left last time.
constexpr std::size_t kFirstShortening = 1 << 16;

std::size_t slab_count(std::size_t planes) { return (planes + kSlabPlanes - 1) / kSlabPlanes; }

struct Offset {
    int x;
    int y;
    int z;
};

constexpr std::array<Offset, kNeighbors> make_offsets() {
    std::array<Offset, kNeighbors> offsets{};
    std::size_t next = 0;
    for (int x = -1; x <= 1; ++x) {
        for (int y = -1; y <= 1; ++y) {
            for (int z = -1; z <= 1; ++z) {
                if (x != 0 || y != 0 || z != 0) {
                    offsets[next++] = {x, y, z};
                }
            }
        }
    }
    return offsets;
}
constexpr std::array<Offset, kNeighbors> kOffsets = make_offsets();

// Three neighboring planes, each with one voxel of `fill` around it, also beyond the grid.
template <typename T>
class PaddedPlanes {
public:
    PaddedPlanes(const GridShape& shape, T fill)
        : shape_(shape), fill_(fill), row_(shape.z + 2), plane_((shape.y + 2) * row_) {
        for (std::vector<T>& plane : planes_) {
            plane.assign(plane_, fill);
        }
    }

    // Makes `x` the middle plane. `copy_row(from, to)` writes the row of the grid that starts at
    // the voxel `from`. Going to the next plane keeps the two planes that stay.
    template <typename CopyRow>
    void move_to(std::size_t x, bool next, const CopyRow& copy_row) {
        if (next) {
            std::rotate(planes_.begin(), planes_.begin() + 1, planes_.end());
        } else {
            load(0, x, 0, copy_row);
            load(1, x, 1, copy_row);
        }
        load(2, x, 2, copy_row);
    }

    // The first voxel of the row y of the plane at -1, 0 or 1 from the middle one. y may be one
    // row outside the grid.
    const T* row(int x, std::ptrdiff_t y) const {
        return planes_[static_cast<std::size_t>(x + 1)].data() +
               static_cast<std::size_t>(y + 1) * row_ + 1;
    }

private:
    // Fills the plane `slot` with the plane x + step - 1 of the grid.
    template <typename CopyRow>
    void load(std::size_t slot, std::size_t x, std::size_t step, const CopyRow& copy_row) {
        std::vector<T>& plane = planes_[slot];
        if (x + step < 1 || x + step > shape_.x) {
            std::fill(plane.begin(), plane.end(), fill_);
            return;
        }
        const std::size_t first = (x + step - 1) * shape_.plane();
        for (std::size_t y = 0; y < shape_.y; ++y) {
            copy_row(first + y * shape_.z, plane.data() + (y + 1) * row_ + 1);
        }
    }

    GridShape shape_;
    T fill_;
    std::size_t row_;
    std::size_t plane_;
    std::array<std::vector<T>, 3> planes_;
};

// The slopes of one run of voxels inside the solid, along z.
class RunCodes {
public:
    explicit RunCodes(std::size_t length) : best_(length), better_(length) {}

    void start(std::uint8_t* codes, std::size_t length) {
        std::fill_n(best_.begin(), length, 0.0);
        std::fill_n(codes, length, kFlat);
    }

    // Takes the neighbor `code` where it is steeper than all before it.
    void compare(const double* here, const double* there, const std::int32_t* body,
                 const std::int32_t* other, double distance, std::uint8_t code, std::size_t length,
                 std::uint8_t* codes) {
        double* best = best_.data();
        std::uint64_t* better = better_.data();
        std::uint64_t any = 0;
        if (body == nullptr) {
            for (std::size_t i = 0; i < length; ++i) {
                const double slope = (there[i] - here[i]) / distance;
                const bool steeper = slope > best[i];
                best[i] = steeper ? slope : best[i];
                better[i] = steeper;
                any |= better[i];
            }
        } else {
            for (std::size_t i = 0; i < length; ++i) {
                const double slope = (there[i] - here[i]) / distance;
                const bool steeper = slope > best[i] && body[i] == other[i];
                best[i] = steeper ? slope : best[i];
                better[i] = steeper;
                any |= better[i];
            }
        }
        if (any != 0) {
            for (std::size_t i = 0; i < length; ++i) {
                codes[i] = better[i] != 0 ? code : codes[i];
            }
        }
    }

private:
    std::vector<double> best_;
    std::vector<std::uint64_t> better_;
};

struct AscentWorker {
    PaddedPlanes<double> values;
    PaddedPlanes<std::int32_t> bodies;
    RunCodes run;

    AscentWorker(const GridShape& shape, bool has_bodies)
        : values(shape, 0.0),
          bodies(has_bodies ? shape : GridShape{0, 0, 0}, 0),
          run(shape.z) {}
};

// Pairs of basins with a pass, in any order and more than once until they are shortened.
class PassList {
public:
    void add(std::int32_t a, std::int32_t b, double value) {
        const std::int32_t first = std::min(a, b);
        const std::int32_t second = std::max(a, b);
        // Neighboring voxels often share the pair.
        if (!passes_.empty() && passes_.back().first == first && passes_.back().second == second) {
            passes_.back().value = std::max(passes_.back().value, value);
            return;
        }
        if (passes_.size() >= limit_) {
            shorten();
        }
        passes_.push_back({first, second, value});
    }

    void add(const PassList& other) {
        for (const BasinPass& pass : other.passes_) {
            add(pass.first, pass.second, pass.value);
        }
    }

    // Sorts the pairs and keeps the highest pass of each.
    void shorten() {
        std::sort(passes_.begin(), passes_.end(), [](const BasinPass& a, const BasinPass& b) {
            return a.first != b.first ? a.first < b.first : a.second < b.second;
        });
        std::size_t kept = 0;
        for (const BasinPass& pass : passes_) {
            if (kept > 0 && passes_[kept - 1].first == pass.first &&
                passes_[kept - 1].second == pass.second) {
                passes_[kept - 1].value = std::max(passes_[kept - 1].value, pass.value);
            } else {
                passes_[kept++] = pass;
            }
        }
        passes_.resize(kept);
        limit_ = std::max(kFirstShortening, 2 * kept);
    }

    std::vector<BasinPass> take() { return std::move(passes_); }
    void clear() { passes_ = {}; }

private:
    std::vector<BasinPass> passes_;
    std::size_t limit_ = kFirstShortening;
};

}  // namespace

void steepest_ascent(const GridShape& shape, const double* values, const unsigned char* inside,
                     const std::int32_t* bodies, const std::array<double, kNeighbors>& distances,
                     std::size_t threads, std::uint8_t* codes) {
    if (shape.cells() == 0) {
        return;
    }
    // Where the codes of every slab start.
    const std::size_t slabs = slab_count(shape.x);
    const std::size_t slab_cells = kSlabPlanes * shape.plane();
    std::vector<std::size_t> start(slabs + 1, 0);
    for_each_block(slabs, threads, [&](std::size_t, std::size_t slab) {
        const unsigned char* end = inside + std::min(shape.cells(), (slab + 1) * slab_cells);
        start[slab + 1] =
            static_cast<std::size_t>(std::count_if(inside + slab * slab_cells, end,
                                                   [](unsigned char cell) { return cell != 0; }));
    });
    for (std::size_t slab = 0; slab < slabs; ++slab) {
        start[slab + 1] += start[slab];
    }

    const std::size_t workers = std::min(threads, slabs);
    std::vector<AscentWorker> state;
    state.reserve(workers);
    for (std::size_t worker = 0; worker < workers; ++worker) {
        state.emplace_back(shape, bodies != nullptr);
    }
    const auto copy_values = [&](std::size_t from, double* to) {
        for (std::size_t z = 0; z < shape.z; ++z) {
            to[z] = inside[from + z] != 0 ? values[from + z] : 0.0;
        }
    };
    const auto copy_bodies = [&](std::size_t from, std::int32_t* to) {
        std::copy_n(bodies + from, shape.z, to);
    };
    for_each_block(slabs, threads, [&](std::size_t worker, std::size_t slab) {
        AscentWorker& own = state[worker];
        std::uint8_t* code = codes + start[slab];
        const std::size_t x0 = slab * kSlabPlanes;
        const std::size_t x1 = std::min(shape.x, x0 + kSlabPlanes);
        for (std::size_t x = x0; x < x1; ++x) {
            own.values.move_to(x, x > x0, copy_values);
            if (bodies != nullptr) {
                own.bodies.move_to(x, x > x0, copy_bodies);
            }
            for (std::size_t y = 0; y < shape.y; ++y) {
                const unsigned char* row = inside + x * shape.plane() + y * shape.z;
                const auto row_y = static_cast<std::ptrdiff_t>(y);
                std::size_t z = 0;
                for (;;) {
                    while (z < shape.z && row[z] == 0) {
                        ++z;
                    }
                    if (z == shape.z) {
                        break;
                    }
                    const std::size_t z0 = z;
                    while (z < shape.z && row[z] != 0) {
                        ++z;
                    }
                    const std::size_t length = z - z0;
                    own.run.start(code, length);
                    const double* here = own.values.row(0, row_y) + z0;
                    const std::int32_t* body =
                        bodies == nullptr ? nullptr : own.bodies.row(0, row_y) + z0;
                    for (std::size_t k = 0; k < kNeighbors; ++k) {
                        const Offset& to = kOffsets[k];
                        const double* there = own.values.row(to.x, row_y + to.y) + z0 + to.z;
                        const std::int32_t* other =
                            bodies == nullptr ? nullptr
                                              : own.bodies.row(to.x, row_y + to.y) + z0 + to.z;
                        own.run.compare(here, there, body, other, distances[k],
                                        static_cast<std::uint8_t>(k), length, code);
                    }
                    code += length;
                }
            }
        }
    });
}

std::vector<BasinPass> basin_passes(const GridShape& shape, const std::int32_t* basins,
                                    const double* values, std::size_t threads) {
    if (shape.cells() == 0) {
        return {};
    }
    const std::size_t slabs = slab_count(shape.x);
    std::vector<PassList> found(std::min(threads, slabs));
    for_each_block(slabs, threads, [&](std::size_t worker, std::size_t slab) {
        PassList& own = found[worker];
        const std::size_t x1 = std::min(shape.x, (slab + 1) * kSlabPlanes);
        for (std::size_t x = slab * kSlabPlanes; x < x1; ++x) {
            for (std::size_t y = 0; y < shape.y; ++y) {
                const std::size_t row = x * shape.plane() + y * shape.z;
                // One of each pair of opposite neighbors, so that every pair of voxels is seen once.
                for (std::size_t k = kNeighbors / 2; k < kNeighbors; ++k) {
                    const Offset& to = kOffsets[k];
                    if (x + static_cast<std::size_t>(to.x) >= shape.x || (to.y < 0 && y == 0) ||
                        (to.y > 0 && y + 1 == shape.y)) {
                        continue;
                    }
                    const std::ptrdiff_t step =
                        (to.x * static_cast<std::ptrdiff_t>(shape.y) + to.y) *
                            static_cast<std::ptrdiff_t>(shape.z) +
                        to.z;
                    const std::size_t z0 = to.z < 0 ? 1U : 0U;
                    const std::size_t z1 = to.z > 0 ? shape.z - 1 : shape.z;
                    const std::int32_t* here = basins + row;
                    const std::int32_t* there = here + step;
                    // Most rows have no border between basins: this loop is fast, the next is not.
                    std::int32_t any = 0;
                    for (std::size_t z = z0; z < z1; ++z) {
                        any |= static_cast<std::int32_t>((here[z] >= 0) & (there[z] >= 0) &
                                                         (here[z] != there[z]));
                    }
                    if (any == 0) {
                        continue;
                    }
                    const double* value = values + row;
                    for (std::size_t z = z0; z < z1; ++z) {
                        if (here[z] >= 0 && there[z] >= 0 && here[z] != there[z]) {
                            own.add(here[z], there[z],
                                    std::min(value[z],
                                             value[step + static_cast<std::ptrdiff_t>(z)]));
                        }
                    }
                }
            }
        }
    });
    PassList all = std::move(found.front());
    for (std::size_t worker = 1; worker < found.size(); ++worker) {
        all.add(found[worker]);
        found[worker].clear();
    }
    all.shorten();
    return all.take();
}

template <typename Index>
void basins_of_ways(const Index* next, std::size_t count, std::int32_t* basins) {
    constexpr std::int32_t kOpen = -1;
    constexpr std::int32_t kOnTheWay = -2;
    std::int32_t ends = 0;
    for (std::size_t i = 0; i < count; ++i) {
        if (next[i] < 0 || static_cast<std::size_t>(next[i]) >= count) {
            throw std::invalid_argument("a way leads out of the list of voxels");
        }
        if (static_cast<std::size_t>(next[i]) != i) {
            basins[i] = kOpen;
        } else if (ends == std::numeric_limits<std::int32_t>::max()) {
            throw std::invalid_argument("the ways have too many ends");
        } else {
            basins[i] = ends++;
        }
    }
    // Every voxel is passed twice at most: a way stops where another one has been before.
    for (std::size_t first = 0; first < count; ++first) {
        std::size_t i = first;
        while (basins[i] == kOpen) {
            basins[i] = kOnTheWay;
            i = static_cast<std::size_t>(next[i]);
        }
        const std::int32_t end = basins[i];
        if (end == kOnTheWay) {
            throw std::invalid_argument("a way leads back to itself");
        }
        for (i = first; basins[i] == kOnTheWay; i = static_cast<std::size_t>(next[i])) {
            basins[i] = end;
        }
    }
}

template void basins_of_ways(const std::int32_t*, std::size_t, std::int32_t*);
template void basins_of_ways(const std::int64_t*, std::size_t, std::int32_t*);

}  // namespace mrfoundry::native
