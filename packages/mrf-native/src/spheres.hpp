// The loops with which mrf-analysis finds the thick part of a feeding zone.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "basins.hpp"

namespace mrfoundry::native {

// Where a voxel lies in relation to a set of spheres, or where its climb ends.
inline constexpr std::uint8_t kOutside = 0;
inline constexpr std::uint8_t kInDoubt = 2;
inline constexpr std::uint8_t kCovered = 3;

// For every voxel, whether its center lies in one of the spheres. `level` holds 0 for a voxel that
// is no center, and i for the center of a sphere with the radius radii[i - 1]. A voxel is in doubt
// when the squared distance and the squared radius differ by at most `doubt` times the square of
// the largest radius for the sphere that reaches it best. The result does not depend on `threads`.
void cover_with_spheres(const GridShape& shape, const std::uint8_t* level,
                        const std::vector<double>& radii, const std::array<double, 3>& spacing,
                        double doubt, std::size_t threads, std::uint8_t* covered);

// Follows the steepest ascent from every voxel inside the solid while the slope is at least
// `least_slope`, and writes over `covered` where that leads: kCovered when it meets a covered
// voxel, else kInDoubt when it meets one in doubt, else kOutside. Voxels outside the solid keep
// what they have. `codes` holds the ascent of every voxel inside, in C order, as steepest_ascent
// gives it. Throws std::invalid_argument for a code that is no neighbor or leads out of the solid.
void climb_to_covered(const GridShape& shape, const double* values, const unsigned char* inside,
                      const std::uint8_t* codes, const std::array<double, kNeighbors>& distances,
                      double least_slope, std::uint8_t* covered);

}  // namespace mrfoundry::native
