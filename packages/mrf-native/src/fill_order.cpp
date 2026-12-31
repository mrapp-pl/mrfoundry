#include "fill_order.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace mrfoundry::native {
namespace {

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();
// A pool counts as full when no more than this part of it is empty: rounding only.
constexpr double kRounding = 1e-12;

// A connected part of the metal below some level. It begins at the layer `low`, either on a floor
// or where its children join, and ends below the layer at which it joins others.
struct Pool {
    std::int64_t low = 0;
    std::int32_t parent = -1;
    std::int32_t waiting = 0;        // children that are not full
    std::vector<std::int64_t> area;  // cells of each layer from `low` on
    std::vector<double> reached;     // per layer: metal poured when the level is at its middle
    std::vector<std::size_t> rim;    // cells of the layer above it, in the parent
    std::size_t layer = 0;           // the layer that fills now, counted from `low`
    double held = 0.0;               // metal in that layer
    double rest = 0.0;               // room that is left
    double room = 0.0;               // room when empty
    bool full = false;
    std::int32_t upward = -1;        // a full pool: one above it that holds its surface
    double share = 0.0;              // part of the metal that arrives now
    std::int64_t searched = -1;      // the last surface that this pool was part of
};

struct Arrival {
    std::size_t cell;
    double share;
    std::int64_t from;  // the layer the metal comes from
};

class Filling {
public:
    Filling(const GridShape& shape, const unsigned char* metal)
        : layers_(shape.x), rows_(shape.y), columns_(shape.z), plane_(shape.plane()),
          metal_(metal), pool_of_(shape.cells(), -1), seen_(shape.cells(), -1),
          arrivals_(shape.x) {
        build();
    }

    FillSummary run(const std::vector<std::size_t>& inlets, const std::vector<double>& shares,
                    double* reached) {
        double poured = 0.0;
        for (;;) {
            const double stuck = route(inlets, shares);
            if (active_.empty()) break;
            double amount = std::numeric_limits<double>::infinity();
            for (const std::int32_t at : active_) {
                amount = std::min(amount, pools_[at].rest / pools_[at].share);
            }
            for (const std::int32_t at : active_) pour(pools_[at], poured, amount);
            poured += amount;
            summary_.refused += stuck * amount;
        }
        for (std::size_t cell = 0; cell < pool_of_.size(); ++cell) {
            const std::int32_t at = pool_of_[cell];
            reached[cell] =
                at < 0 ? kNaN
                       : pools_[at].reached[cell / plane_ - static_cast<std::size_t>(pools_[at].low)];
        }
        return summary_;
    }

private:
    // Calls `visit` for the neighbors of a cell in its own layer.
    template <typename Visit>
    void beside(std::size_t cell, Visit visit) const {
        const std::size_t at = cell % plane_;
        const std::size_t row = at / columns_;
        const std::size_t column = at % columns_;
        if (row > 0) visit(cell - columns_);
        if (row + 1 < rows_) visit(cell + columns_);
        if (column > 0) visit(cell - 1);
        if (column + 1 < columns_) visit(cell + 1);
    }

    bool metal_below(std::size_t cell) const { return cell >= plane_ && metal_[cell - plane_]; }

    // Finds the pools from the lowest layer up.
    void build() {
        std::vector<std::int32_t> part(plane_);      // connected part of the layer, -1 outside
        std::vector<std::int32_t> group;             // union-find over these parts
        std::vector<std::int64_t> cells;             // cells of each part
        std::vector<std::int32_t> below;             // pools under the layer
        std::vector<std::int32_t> part_above;        // per pool: a part of the layer above it
        std::vector<std::int32_t> pool_of_group;
        std::vector<std::size_t> stack;
        const auto find = [&](std::int32_t at) {
            while (group[at] != at) at = group[at] = group[group[at]];
            return at;
        };
        for (std::size_t layer = 0; layer < layers_; ++layer) {
            const std::size_t first = layer * plane_;
            std::fill(part.begin(), part.end(), -1);
            group.clear();
            cells.clear();
            below.clear();
            for (std::size_t start = first; start < first + plane_; ++start) {
                if (!metal_[start] || part[start - first] >= 0) continue;
                const auto number = static_cast<std::int32_t>(group.size());
                group.push_back(number);
                cells.push_back(0);
                part[start - first] = number;
                stack.assign(1, start);
                while (!stack.empty()) {
                    const std::size_t cell = stack.back();
                    stack.pop_back();
                    ++cells[number];
                    if (metal_below(cell)) {
                        const std::int32_t under = pool_of_[cell - plane_];
                        if (part_above[under] < 0) {
                            part_above[under] = number;
                            below.push_back(under);
                        } else {
                            group[find(number)] = find(part_above[under]);
                        }
                    }
                    beside(cell, [&](std::size_t next) {
                        if (metal_[next] && part[next - first] < 0) {
                            part[next - first] = number;
                            stack.push_back(next);
                        }
                    });
                }
            }
            // One pool under a group goes on; none or several begin a new one.
            const std::size_t parts = group.size();
            std::vector<std::int32_t> children(parts, 0);
            for (const std::int32_t under : below) ++children[find(part_above[under])];
            pool_of_group.assign(parts, -1);
            for (const std::int32_t under : below) {
                const std::int32_t at = find(part_above[under]);
                if (children[at] == 1) pool_of_group[at] = under;
            }
            for (std::size_t i = 0; i < parts; ++i) {
                const std::int32_t at = find(static_cast<std::int32_t>(i));
                if (pool_of_group[at] < 0) {
                    pool_of_group[at] = static_cast<std::int32_t>(pools_.size());
                    pools_.emplace_back();
                    pools_.back().low = static_cast<std::int64_t>(layer);
                    pools_.back().waiting = children[at];
                    part_above.push_back(-1);
                }
                std::vector<std::int64_t>& area = pools_[pool_of_group[at]].area;
                const std::size_t index = layer - pools_[pool_of_group[at]].low;
                if (area.size() <= index) area.resize(index + 1, 0);
                area[index] += cells[i];
            }
            for (const std::int32_t under : below) {
                const std::int32_t at = pool_of_group[find(part_above[under])];
                if (at != under) pools_[under].parent = at;
                part_above[under] = -1;
            }
            for (std::size_t cell = first; cell < first + plane_; ++cell) {
                if (!metal_[cell]) continue;
                const std::int32_t at = pool_of_group[find(part[cell - first])];
                pool_of_[cell] = at;
                if (metal_below(cell) && pool_of_[cell - plane_] != at) {
                    pools_[pool_of_[cell - plane_]].rim.push_back(cell);
                }
            }
        }
        for (Pool& pool : pools_) {
            for (const std::int64_t area : pool.area) pool.room += static_cast<double>(area);
            pool.rest = pool.room;
            pool.reached.assign(pool.area.size(), kNaN);
        }
    }

    bool full(std::size_t cell) const {
        const Pool& pool = pools_[pool_of_[cell]];
        return pool.full || cell / plane_ < static_cast<std::size_t>(pool.low) + pool.layer;
    }

    // Finds the pools that the metal reaches now, and their shares. Returns the share that finds
    // no room.
    double route(const std::vector<std::size_t>& inlets, const std::vector<double>& shares) {
        for (const std::int32_t at : active_) pools_[at].share = 0.0;
        active_.clear();
        double stuck = 0.0;
        for (std::size_t i = 0; i < inlets.size(); ++i) {
            if (shares[i] <= 0.0) continue;
            const auto from = static_cast<std::int64_t>(inlets[i] / plane_);
            if (!full(inlets[i])) {
                fall({inlets[i], shares[i], from});
                continue;
            }
            const std::int32_t at = surface_above(pool_of_[inlets[i]]);
            if (!pools_[at].full) {
                give(at, shares[i]);
            } else if (pools_[at].parent < 0) {
                stuck += shares[i];
            } else {
                const std::size_t rim = pools_[at].rim.front();
                arrivals_[rim / plane_].push_back(
                    {rim, shares[i], static_cast<std::int64_t>(rim / plane_)});
            }
        }
        // Metal only goes down from here, so each layer is done once.
        for (std::size_t layer = layers_; layer-- > 0;) {
            if (!arrivals_[layer].empty()) spread(layer);
        }
        return stuck;
    }

    // The pool that holds the surface over a full pool: the first one upward that is not full, or
    // that is full and stands at a rim or has nothing above it.
    std::int32_t surface_above(std::int32_t at) {
        std::int32_t top = at;
        while (pools_[top].full) {
            std::int32_t next = pools_[top].upward;
            if (next < 0) {
                next = pools_[top].parent;
                if (next < 0 || pools_[next].waiting > 0) break;
            }
            top = next;
        }
        while (at != top) {
            const std::int32_t next =
                pools_[at].upward >= 0 ? pools_[at].upward : pools_[at].parent;
            pools_[at].upward = top;
            at = next;
        }
        return top;
    }

    void give(std::int32_t at, double share) {
        if (pools_[at].share == 0.0) active_.push_back(at);
        pools_[at].share += share;
    }

    // Metal at a cell that is not full goes down to a floor or a surface.
    void fall(Arrival metal) {
        while (metal_below(metal.cell) && !full(metal.cell - plane_)) {
            if (pools_[pool_of_[metal.cell]].waiting == 0) break;
            metal.cell -= plane_;
        }
        const std::int32_t at = pool_of_[metal.cell];
        const Pool& pool = pools_[at];
        // Whatever comes into a pool without other pools below it ends at its level.
        const std::int64_t to = pool.waiting == 0
                                    ? pool.low + static_cast<std::int64_t>(pool.layer)
                                    : static_cast<std::int64_t>(metal.cell / plane_);
        summary_.largest_fall = std::max(summary_.largest_fall, metal.from - to);
        if (pool.waiting == 0) {
            give(at, metal.share);
        } else {
            arrivals_[metal.cell / plane_].push_back(metal);
        }
    }

    // Metal on the floors and full pools of one layer leaves over their open edges.
    void spread(std::size_t layer) {
        struct Surface {
            std::vector<std::size_t> open;  // one entry per face to an open cell
            double share = 0.0;
            std::int64_t from = 0;
        };
        std::vector<Surface> surfaces;
        const std::int64_t first = searches_;
        std::vector<std::size_t> cells;
        for (const Arrival& metal : arrivals_[layer]) {
            if (seen_[metal.cell] < first) {
                Surface surface;
                const std::int64_t number = searches_++;
                bool wet = false;
                const auto enter = [&](std::size_t cell) {
                    if (seen_[cell] == number) return;
                    if (metal_below(cell) && !full(cell - plane_)) {
                        surface.open.push_back(cell);
                        return;
                    }
                    seen_[cell] = number;
                    cells.push_back(cell);
                };
                cells.clear();
                enter(metal.cell);
                for (std::size_t i = 0; i < cells.size(); ++i) {
                    const std::size_t cell = cells[i];
                    if (metal_below(cell)) {
                        // A full pool: its whole surface is at this level.
                        Pool& pool = pools_[pool_of_[cell - plane_]];
                        wet = true;
                        if (pool.searched != number) {
                            pool.searched = number;
                            for (const std::size_t other : pool.rim) enter(other);
                        }
                    }
                    beside(cell, [&](std::size_t next) {
                        if (metal_[next]) enter(next);
                    });
                }
                if (surface.open.empty()) {
                    throw std::logic_error("the metal finds no way down from a rim");
                }
                surface.from = wet ? static_cast<std::int64_t>(layer) : metal.from;
                surfaces.push_back(std::move(surface));
            }
            Surface& surface = surfaces[static_cast<std::size_t>(seen_[metal.cell] - first)];
            surface.share += metal.share;
            surface.from = std::max(surface.from, metal.from);
        }
        arrivals_[layer].clear();
        for (const Surface& surface : surfaces) {
            const double part = surface.share / static_cast<double>(surface.open.size());
            for (const std::size_t cell : surface.open) fall({cell, part, surface.from});
        }
    }

    // Adds the metal of one step to a pool: `amount` is poured in all after `poured`.
    void pour(Pool& pool, double poured, double amount) {
        const double volume = amount * pool.share;
        const bool fills = pool.rest - volume <= kRounding * pool.room;
        double given = 0.0;
        while (pool.layer < pool.area.size()) {
            const auto area = static_cast<double>(pool.area[pool.layer]);
            const double after = fills ? area : pool.held + (volume - given);
            double& reached = pool.reached[pool.layer];
            if (std::isnan(reached) && after >= area / 2.0) {
                const double needed = given + area / 2.0 - pool.held;
                reached = poured + std::clamp(needed / pool.share, 0.0, amount);
            }
            if (after < area) {
                pool.held = after;
                break;
            }
            given += area - pool.held;
            pool.held = 0.0;
            ++pool.layer;
        }
        pool.rest -= volume;
        // Rounding can end the last layer without `fills`; the pool is full all the same.
        if (pool.layer == pool.area.size()) {
            pool.full = true;
            if (pool.parent >= 0) --pools_[pool.parent].waiting;
        }
    }

    std::size_t layers_;
    std::size_t rows_;
    std::size_t columns_;
    std::size_t plane_;
    const unsigned char* metal_;
    std::vector<std::int32_t> pool_of_;
    std::vector<std::int64_t> seen_;  // the last surface that a cell was part of
    std::vector<Pool> pools_;
    std::vector<std::vector<Arrival>> arrivals_;  // per layer
    std::vector<std::int32_t> active_;
    std::int64_t searches_ = 0;
    FillSummary summary_;
};

}  // namespace

FillSummary fill_order(const GridShape& shape, const unsigned char* metal,
                       const std::vector<std::size_t>& inlets, const std::vector<double>& shares,
                       double* reached) {
    return Filling(shape, metal).run(inlets, shares, reached);
}

}  // namespace mrfoundry::native
