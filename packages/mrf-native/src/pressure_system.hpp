// The linear system of the pressure in the filling solver, and its solution.
//
// Plain C++20 without Python. The unknowns are cells of a grid. Each has one equation:
//
//     diagonal * x - (sum of x over its linked neighbors) = b
//
// where the diagonal is at least the number of links. The method is conjugate gradients with one
// multigrid cycle as preconditioner. Coarse unknowns are blocks of 2 x 2 x 2 cells. See
// docs/theory/filling-solver.md, "The fast solver".

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "thread_team.hpp"

namespace mrfoundry::native {

class PressureSystem {
public:
    using Index = std::uint32_t;
    static constexpr Index kNone = 0xFFFFFFFFU;

    // The unknowns of one grid: first the cells with an even sum of the coordinates, then the odd
    // ones, each in the order of the grid. A link joins cells of different kinds only, so all cells
    // of one kind can be updated at the same time.
    struct Level {
        std::array<std::size_t, 3> shape{};
        std::size_t count = 0;
        std::size_t even = 0;
        std::vector<Index> cell;       // flat index in the grid of the level
        std::vector<Index> near;       // six for each unknown: low and high along x, y, z;
                                       // `count` for none
        std::vector<double> link;      // the same order; empty on the finest level: all 1
        std::vector<double> diagonal;
        std::vector<Index> parent;     // unknown of the next coarser level
        std::vector<Index> number;     // by cell of the grid: the unknown, or kNone
        std::vector<double> x;         // one more than `count`: the last stays 0
        std::vector<double> b;
        // For each kind and each plane along x: its first unknown; and the end.
        std::array<std::vector<Index>, 2> plane_first;
    };

    explicit PressureSystem(const std::array<std::size_t, 3>& shape);

    // Numbers the cells for which `chosen` is not 0. `cells` holds them, and maybe others, in
    // ascending order. The caller then fills near and diagonal of `finest`.
    void number_cells(ThreadTeam& team, const std::vector<Index>& cells,
                      const std::vector<std::uint8_t>& chosen);

    [[nodiscard]] Level& finest() { return levels_.front(); }

    // Solves for `solution`, which holds a first guess, until no equation is off by more than
    // `tolerance`. `right_side` is used up. Returns the number of cycles; throws std::runtime_error
    // if they are more than a fixed limit.
    std::size_t solve(ThreadTeam& team, std::vector<double>& solution, double tolerance);

    [[nodiscard]] std::size_t bytes() const;

private:
    void add_coarse_levels(ThreadTeam& team);
    static void coarsen(ThreadTeam& team, Level& fine, Level& coarse);
    void cycle(ThreadTeam& team, std::size_t index, bool from_zero);

    std::vector<Level> levels_;
    std::size_t used_ = 1;
    std::vector<double> direction_;  // one more than the unknowns: the last stays 0
    std::vector<double> image_;      // the matrix times the direction
    std::vector<double> block_values_;
};

}  // namespace mrfoundry::native
