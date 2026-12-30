// The loops with which mrf-analysis divides a casting into basins.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace mrfoundry::native {

// A grid in C order: the last axis runs fastest.
struct GridShape {
    std::size_t x;
    std::size_t y;
    std::size_t z;

    std::size_t plane() const { return y * z; }
    std::size_t cells() const { return x * y * z; }
};

inline constexpr std::size_t kNeighbors = 26;
// The code of a voxel without a strictly higher neighbor.
inline constexpr std::uint8_t kFlat = 255;

// For every voxel inside the solid, in C order, the number of the neighbor to which `values` rises
// most steeply, or kFlat. The neighbors are numbered in the order of their offsets, from
// (-1, -1, -1) to (1, 1, 1) without (0, 0, 0); of equal slopes the first wins. `distances` holds
// the distance to each. A voxel outside the solid counts as 0, whatever it holds. `bodies` is null
// or the body of every voxel; then only a neighbor in the same body counts. The codes do not
// depend on `threads`.
//
// `inside` holds 0 or 1 per voxel. `codes` has room for as many voxels as are inside.
void steepest_ascent(const GridShape& shape, const double* values, const unsigned char* inside,
                     const std::int32_t* bodies, const std::array<double, kNeighbors>& distances,
                     std::size_t threads, std::uint8_t* codes);

// Two basins that touch, first < second, and the highest pass between them.
struct BasinPass {
    std::int32_t first;
    std::int32_t second;
    double value;
};

// For every pair of basins with neighboring voxels u and v, the largest min(values[u], values[v]),
// in the order of (first, second). `basins` holds the basin of every voxel, negative outside.
// `values` is only read at voxels next to another basin. The passes do not depend on `threads`.
std::vector<BasinPass> basin_passes(const GridShape& shape, const std::int32_t* basins,
                                    const double* values, std::size_t threads);

// Follows the way of every voxel, from i to next[i] and on, to the voxel that points to itself, and
// writes the number of that end into `basins`. The ends are numbered from 0 in the order of their
// voxels. Throws std::invalid_argument for a way that leaves the list or has no end.
template <typename Index>
void basins_of_ways(const Index* next, std::size_t count, std::int32_t* basins);

}  // namespace mrfoundry::native
