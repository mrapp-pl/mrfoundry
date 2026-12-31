// The order in which metal fills a casting: level pools that spill over rims, without inertia.

#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

#include "basins.hpp"

namespace mrfoundry::native {

struct FillSummary {
    // Largest height, in layers, that metal comes down between the inlet or the pool it leaves and
    // the surface it reaches.
    std::int64_t largest_fall = 0;
    // Metal that arrived at an inlet after everything connected to it was full, in cells, up to
    // the moment at which the last cell filled.
    double refused = 0.0;
};

// Fills the cells of `metal` (0 or 1 each) from the cells `inlets`, which bring the given `shares`
// of the metal. The first axis of `shape` is the height: layer 0 is the lowest. Cells are connected
// over faces.
//
// `reached` gets for every cell the metal poured, in cells, when the level stands at the middle of
// the cell; NaN outside the metal and where no metal arrives. The calculation is serial.
//
// The rules: metal falls straight down to the first floor or liquid surface. In a pool that is not
// full it raises the level. On a floor, or on a pool that is full up to its rim, it spreads over the
// connected floor and full pools of that layer and leaves over all their open edges, in equal parts
// per cell face. Pools whose rims are reached on all sides join.
FillSummary fill_order(const GridShape& shape, const unsigned char* metal,
                       const std::vector<std::size_t>& inlets, const std::vector<double>& shares,
                       double* reached);

}  // namespace mrfoundry::native
