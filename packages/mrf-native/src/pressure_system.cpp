#include "pressure_system.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <sstream>

namespace mrfoundry::native {

namespace {

using Index = PressureSystem::Index;
using Level = PressureSystem::Level;

constexpr std::size_t kSmallestLevel = 64;  // unknowns; a smaller level is only smoothed
constexpr int kSmallestSweeps = 8;
constexpr std::size_t kMostCycles = 20000;  // a mold needs about 10, a long maze some 1000
constexpr std::size_t kMostLevels = 32;

// The larger of the two, or NaN if one of them is. std::max would hide it.
inline double larger(double most, double value) {
    return value <= most || std::isnan(most) ? most : value;
}

// Sum of the neighbors of the unknown i, each times its link.
template <bool Finest>
inline double neighbors(const Level& level, const double* x, std::size_t i) {
    const Index* near = level.near.data() + 6 * i;
    if constexpr (Finest) {
        return ((x[near[0]] + x[near[1]]) + (x[near[2]] + x[near[3]])) + (x[near[4]] + x[near[5]]);
    } else {
        const double* link = level.link.data() + 6 * i;
        return ((link[0] * x[near[0]] + link[1] * x[near[1]]) +
                (link[2] * x[near[2]] + link[3] * x[near[3]])) +
               (link[4] * x[near[4]] + link[5] * x[near[5]]);
    }
}

// Solves the equations of one kind of unknowns with the others as they are.
template <bool Finest>
void smooth(ThreadTeam& team, Level& level, bool odd) {
    const std::size_t first = odd ? level.even : 0;
    const std::size_t count = odd ? level.count - level.even : level.even;
    double* x = level.x.data();
    for_items(team, count, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = first + begin; i < first + end; ++i) {
            x[i] = (level.b[i] + neighbors<Finest>(level, x, i)) / level.diagonal[i];
        }
    });
}

void smooth(ThreadTeam& team, Level& level, bool odd) {
    if (level.link.empty()) {
        smooth<true>(team, level, odd);
    } else {
        smooth<false>(team, level, odd);
    }
}

double sum(const std::vector<double>& values, std::size_t count) {
    double total = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        total += values[i];
    }
    return total;
}

void find_planes(Level& level) {
    const std::size_t plane = level.shape[1] * level.shape[2];
    for (const bool odd : {false, true}) {
        std::vector<Index>& first = level.plane_first[odd ? 1 : 0];
        first.resize(level.shape[0] + 1);
        const auto begin = level.cell.begin() + static_cast<std::ptrdiff_t>(odd ? level.even : 0);
        const auto end = level.cell.begin() +
                         static_cast<std::ptrdiff_t>(odd ? level.count : level.even);
        auto place = begin;
        for (std::size_t x = 0; x <= level.shape[0]; ++x) {
            place = std::lower_bound(place, end, static_cast<Index>(x * plane));
            first[x] = static_cast<Index>(place - level.cell.begin());
        }
    }
}

// Calls work(i) for the unknowns in the planes 2 X and 2 X + 1.
template <typename Work>
void in_planes(const Level& fine, std::size_t coarse_x, bool only_even, const Work& work) {
    const std::size_t low = 2 * coarse_x;
    const std::size_t high = std::min(low + 2, fine.shape[0]);
    for (std::size_t kind = 0; kind < (only_even ? 1U : 2U); ++kind) {
        for (std::size_t i = fine.plane_first[kind][low]; i < fine.plane_first[kind][high]; ++i) {
            work(i);
        }
    }
}

}  // namespace

PressureSystem::PressureSystem(const std::array<std::size_t, 3>& shape) {
    levels_.reserve(kMostLevels);
    levels_.emplace_back();
    levels_[0].shape = shape;
    levels_[0].number.assign(shape[0] * shape[1] * shape[2], kNone);
}

void PressureSystem::number_cells(ThreadTeam& team, const std::vector<Index>& cells,
                                  const std::vector<std::uint8_t>& chosen) {
    Level& level = levels_[0];
    for_items(team, level.count, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            level.number[level.cell[i]] = kNone;
        }
    });
    const Index plane = static_cast<Index>(level.shape[1] * level.shape[2]);
    const Index row = static_cast<Index>(level.shape[2]);
    const auto is_odd = [&](Index cell) {
        const Index in_plane = cell % plane;
        return ((cell / plane + in_plane / row + in_plane % row) & 1U) != 0;
    };
    const std::size_t blocks = block_count(cells.size());
    std::vector<std::array<std::size_t, 2>> first(blocks + 1);
    for_items(team, cells.size(), [&](std::size_t block, std::size_t begin, std::size_t end) {
        std::array<std::size_t, 2> found{};
        for (std::size_t j = begin; j < end; ++j) {
            if (chosen[cells[j]] != 0) {
                ++found[is_odd(cells[j]) ? 1 : 0];
            }
        }
        first[block + 1] = found;
    });
    first[0] = {};
    for (std::size_t block = 0; block < blocks; ++block) {
        first[block + 1][0] += first[block][0];
        first[block + 1][1] += first[block][1];
    }
    level.even = first[blocks][0];
    level.count = level.even + first[blocks][1];
    level.cell.resize(level.count);
    level.near.resize(6 * level.count);
    level.diagonal.resize(level.count);
    level.x.resize(level.count + 1);
    level.b.resize(level.count);
    for_items(team, cells.size(), [&](std::size_t block, std::size_t begin, std::size_t end) {
        std::array<std::size_t, 2> next{first[block][0], level.even + first[block][1]};
        for (std::size_t j = begin; j < end; ++j) {
            const Index cell = cells[j];
            if (chosen[cell] != 0) {
                const std::size_t i = next[is_odd(cell) ? 1 : 0]++;
                level.cell[i] = cell;
                level.number[cell] = static_cast<Index>(i);
            }
        }
    });
}

void PressureSystem::coarsen(ThreadTeam& team, Level& fine, Level& coarse) {
    for (std::size_t a = 0; a < 3; ++a) {
        coarse.shape[a] = (fine.shape[a] + 1) / 2;
    }
    const std::size_t plane = coarse.shape[1] * coarse.shape[2];
    const Index row = static_cast<Index>(coarse.shape[2]);
    const Index fine_plane = static_cast<Index>(fine.shape[1] * fine.shape[2]);
    const Index fine_row = static_cast<Index>(fine.shape[2]);
    coarse.number.resize(coarse.shape[0] * plane);
    fine.parent.resize(fine.count);
    // Which blocks have an unknown. Each plane of blocks is the work of one thread, and only it
    // writes there.
    std::vector<std::array<std::size_t, 2>> first(coarse.shape[0] + 1);
    team.run(coarse.shape[0], [&](std::size_t x) {
        Index* number = coarse.number.data() + x * plane;
        std::fill(number, number + plane, kNone);
        in_planes(fine, x, false, [&](std::size_t i) {
            const Index in_plane = fine.cell[i] % fine_plane;
            const Index place = in_plane / fine_row / 2 * row + in_plane % fine_row / 2;
            fine.parent[i] = static_cast<Index>(x * plane) + place;  // the cell, for now
            number[place] = 0;
        });
        std::array<std::size_t, 2> found{};
        for (std::size_t place = 0; place < plane; ++place) {
            if (number[place] != kNone) {
                ++found[(x + place / row + place % row) & 1U];
            }
        }
        first[x + 1] = found;
    });
    first[0] = {};
    for (std::size_t x = 0; x < coarse.shape[0]; ++x) {
        first[x + 1][0] += first[x][0];
        first[x + 1][1] += first[x][1];
    }
    coarse.even = first.back()[0];
    coarse.count = coarse.even + first.back()[1];
    coarse.cell.resize(coarse.count);
    coarse.near.resize(6 * coarse.count);
    coarse.link.resize(6 * coarse.count);
    coarse.diagonal.resize(coarse.count);
    coarse.x.resize(coarse.count + 1);
    coarse.b.resize(coarse.count);
    team.run(coarse.shape[0], [&](std::size_t x) {
        std::array<std::size_t, 2> next{first[x][0], coarse.even + first[x][1]};
        for (std::size_t place = 0; place < plane; ++place) {
            Index& number = coarse.number[x * plane + place];
            if (number != kNone) {
                const std::size_t i = next[(x + place / row + place % row) & 1U]++;
                number = static_cast<Index>(i);
                coarse.cell[i] = static_cast<Index>(x * plane + place);
                coarse.diagonal[i] = 0.0;
                std::fill_n(coarse.link.begin() + static_cast<std::ptrdiff_t>(6 * i), 6, 0.0);
            }
        }
        in_planes(fine, x, false,
                  [&](std::size_t i) { fine.parent[i] = coarse.number[fine.parent[i]]; });
    });
    // The equations of a block are the sum of those of its cells, with one value in the block. Half
    // of that is what the same differences on the coarser grid would give.
    team.run(coarse.shape[0], [&](std::size_t x) {
        in_planes(fine, x, false, [&](std::size_t i) {
            const Index parent = fine.parent[i];
            double diagonal = fine.diagonal[i];
            for (std::size_t side = 0; side < 6; ++side) {
                const Index near = fine.near[6 * i + side];
                if (near == fine.count) {
                    continue;
                }
                const double link = fine.link.empty() ? 1.0 : fine.link[6 * i + side];
                if (fine.parent[near] == parent) {
                    diagonal -= link;
                } else {
                    coarse.link[6 * parent + side] += 0.5 * link;
                }
            }
            coarse.diagonal[parent] += 0.5 * diagonal;
        });
        const std::array<std::ptrdiff_t, 6> step{
            -static_cast<std::ptrdiff_t>(plane), static_cast<std::ptrdiff_t>(plane),
            -static_cast<std::ptrdiff_t>(row),   static_cast<std::ptrdiff_t>(row),
            -1,                                  1};
        in_planes(fine, x, false, [&](std::size_t i) {
            const std::size_t parent = fine.parent[i];
            if (coarse.diagonal[parent] <= 0.0) {
                coarse.diagonal[parent] = 1.0;  // a whole region without a surface: b is 0
            }
            for (std::size_t side = 0; side < 6; ++side) {
                coarse.near[6 * parent + side] =
                    coarse.link[6 * parent + side] > 0.0
                        ? coarse.number[static_cast<std::size_t>(
                              static_cast<std::ptrdiff_t>(coarse.cell[parent]) + step[side])]
                        : static_cast<Index>(coarse.count);
            }
        });
    });
    find_planes(coarse);
}

void PressureSystem::add_coarse_levels(ThreadTeam& team) {
    find_planes(levels_[0]);
    used_ = 1;
    while (levels_[used_ - 1].count > kSmallestLevel && used_ < kMostLevels) {
        if (used_ == levels_.size()) {
            levels_.emplace_back();
        }
        coarsen(team, levels_[used_ - 1], levels_[used_]);
        ++used_;
        if (levels_[used_ - 1].count == levels_[used_ - 2].count) {
            break;  // lone cells far from each other: no level can make them fewer
        }
    }
}

// One cycle for A x = b on a level. It is symmetric: the way up mirrors the way down.
void PressureSystem::cycle(ThreadTeam& team, std::size_t index, bool from_zero) {
    Level& level = levels_[index];
    if (from_zero) {
        for_items(team, level.count, [&](std::size_t, std::size_t begin, std::size_t end) {
            std::fill(level.x.begin() + static_cast<std::ptrdiff_t>(begin),
                      level.x.begin() + static_cast<std::ptrdiff_t>(end), 0.0);
        });
        level.x[level.count] = 0.0;
    }
    if (index + 1 == used_) {
        for (int sweep = 0; sweep < kSmallestSweeps; ++sweep) {
            smooth(team, level, false);
            smooth(team, level, true);
        }
        for (int sweep = 0; sweep < kSmallestSweeps; ++sweep) {
            smooth(team, level, true);
            smooth(team, level, false);
        }
        return;
    }
    smooth(team, level, false);
    smooth(team, level, true);
    // The odd equations now hold, so only the even ones have something left for the coarse level.
    Level& coarse = levels_[index + 1];
    team.run(coarse.shape[0], [&](std::size_t x) {
        for (const std::vector<Index>& first : coarse.plane_first) {
            std::fill(coarse.b.begin() + first[x], coarse.b.begin() + first[x + 1], 0.0);
        }
        in_planes(level, x, true, [&](std::size_t i) {
            const double around = level.link.empty() ? neighbors<true>(level, level.x.data(), i)
                                                     : neighbors<false>(level, level.x.data(), i);
            coarse.b[level.parent[i]] += level.b[i] + around - level.diagonal[i] * level.x[i];
        });
    });
    // Twice on the coarser level: once would need more cycles the finer the grid is.
    cycle(team, index + 1, true);
    if (index + 2 < used_) {
        cycle(team, index + 1, false);
    }
    // The odd unknowns are calculated anew from the even ones right after this.
    for_items(team, level.even, [&](std::size_t, std::size_t begin, std::size_t end) {
        for (std::size_t i = begin; i < end; ++i) {
            level.x[i] += coarse.x[level.parent[i]];
        }
    });
    smooth(team, level, true);
    smooth(team, level, false);
}

std::size_t PressureSystem::solve(ThreadTeam& team, std::vector<double>& solution,
                                  double tolerance) {
    Level& level = levels_[0];
    const std::size_t count = level.count;
    if (count == 0) {
        return 0;
    }
    add_coarse_levels(team);
    direction_.resize(count + 1);
    image_.resize(count);
    block_values_.resize(block_count(count));
    std::vector<double>& largest = block_values_;
    solution.resize(count + 1);
    solution[count] = 0.0;
    direction_[count] = 0.0;
    // From here on level.b is what is left of the right side, and level.x its cycle.
    for_items(team, count, [&](std::size_t block, std::size_t begin, std::size_t end) {
        double most = 0.0;
        for (std::size_t i = begin; i < end; ++i) {
            level.b[i] += neighbors<true>(level, solution.data(), i) -
                          level.diagonal[i] * solution[i];
            most = larger(most, std::abs(level.b[i]));
        }
        largest[block] = most;
    });
    double before = 0.0;
    for (std::size_t cycles = 0;; ++cycles) {
        double most = 0.0;
        for (const double value : largest) {
            most = larger(most, value);
        }
        if (most <= tolerance) {
            return cycles;
        }
        if (cycles == kMostCycles || !std::isfinite(most)) {
            std::ostringstream text;
            text << "the pressure did not settle in " << cycles
                 << " cycles: an equation is still off by " << most << " m/s, and " << tolerance
                 << " m/s are allowed";
            throw std::runtime_error(text.str());
        }
        cycle(team, 0, true);
        for_items(team, count, [&](std::size_t block, std::size_t begin, std::size_t end) {
            double part = 0.0;
            for (std::size_t i = begin; i < end; ++i) {
                part += level.b[i] * level.x[i];
            }
            block_values_[block] = part;
        });
        const double now = sum(block_values_, block_values_.size());
        const double keep = cycles == 0 ? 0.0 : now / before;
        before = now;
        for_items(team, count, [&](std::size_t, std::size_t begin, std::size_t end) {
            for (std::size_t i = begin; i < end; ++i) {
                direction_[i] = level.x[i] + (cycles == 0 ? 0.0 : keep * direction_[i]);
            }
        });
        for_items(team, count, [&](std::size_t block, std::size_t begin, std::size_t end) {
            double part = 0.0;
            for (std::size_t i = begin; i < end; ++i) {
                image_[i] = level.diagonal[i] * direction_[i] -
                            neighbors<true>(level, direction_.data(), i);
                part += image_[i] * direction_[i];
            }
            block_values_[block] = part;
        });
        const double curvature = sum(block_values_, block_values_.size());
        const double way = curvature > 0.0 ? now / curvature : 0.0;
        for_items(team, count, [&](std::size_t block, std::size_t begin, std::size_t end) {
            double left = 0.0;
            for (std::size_t i = begin; i < end; ++i) {
                solution[i] += way * direction_[i];
                level.b[i] -= way * image_[i];
                left = larger(left, std::abs(level.b[i]));
            }
            largest[block] = left;
        });
    }
}

std::size_t PressureSystem::bytes() const {
    std::size_t total = 0;
    const auto add = [&](const auto& values) {
        total += values.capacity() * sizeof(values[0]);
    };
    for (const Level& level : levels_) {
        add(level.cell);
        add(level.near);
        add(level.link);
        add(level.diagonal);
        add(level.parent);
        add(level.number);
        add(level.x);
        add(level.b);
    }
    add(direction_);
    add(image_);
    add(block_values_);
    return total;
}

}  // namespace mrfoundry::native
