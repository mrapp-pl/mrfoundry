// Flow of a liquid with a free surface into a mold on a grid of cubic cells.
//
// Plain C++20 without Python: native.cpp binds it. SI units. The scheme is that of
// mrfoundry.flow.ReferenceFillingSolver, step by step and with the same names;
// docs/theory/filling-solver.md derives it. Only the pressure is found in another way
// (pressure_system.hpp), and the work is limited to the cells around the liquid.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <vector>

#include "pressure_system.hpp"
#include "thread_team.hpp"

namespace mrfoundry::native {

// The numbers of the scheme. mrfoundry.flow.scheme has their values and reasons.
struct FillingNumbers {
    double courant_number = 0.0;
    double max_transport_courant_number = 0.0;
    double wave_step_factor = 0.0;
    double solved_fill = 0.0;
    double capped_fill = 0.0;
    double almost_full = 0.0;
    double almost_empty = 0.0;
    double min_surface_distance = 0.0;
    double max_surface_distance = 0.0;
    double drop_end_fill = 0.0;
    double rounding_fill = 0.0;
    double smallest_way = 0.0;
    double full_region_room = 0.0;
    std::int64_t extrapolated_layers = 0;
    std::int64_t settle_passes = 0;
    // The largest error of the volume of a cell that the pressure may leave in a step, in cells.
    double pressure_tolerance = 0.0;
};

struct FillingInput {
    std::array<std::size_t, 3> shape{};
    const std::uint8_t* open = nullptr;   // 0 or 1 for each cell, in C order
    const std::uint8_t* inlet = nullptr;  // the same; no cell is both
    const double* fill = nullptr;         // 0 to 1, 0 where not open
    double voxel_m = 0.0;
    std::array<double, 3> gravity{};
    std::array<double, 3> inlet_velocity{};
    double inlet_stop_time_s = std::numeric_limits<double>::infinity();
    FillingNumbers numbers;
};

class FillingFlow {
public:
    // Copies what it needs. Throws std::invalid_argument for a grid with too many cells.
    explicit FillingFlow(const FillingInput& input);

    // Goes on to exactly `time_s`, or makes `max_steps` steps if that is less. Returns whether the
    // time was reached. The result does not depend on `threads`, nor on how `max_steps` cuts the
    // way. After an exception the object is of no more use.
    bool advance(double time_s, std::int64_t max_steps, std::int64_t threads);

    // Write the state of the inner cells, in C order. `velocity` takes three values for each cell.
    void copy_fill(double* fill) const;
    void copy_velocity(double* velocity) const;
    void copy_pressure_over_density(double* pressure) const;

    [[nodiscard]] const std::array<std::size_t, 3>& shape() const noexcept { return inner_; }
    [[nodiscard]] double time_s() const noexcept { return time_s_; }
    [[nodiscard]] std::int64_t steps() const noexcept { return steps_; }
    [[nodiscard]] double inflow_cells() const noexcept { return inflow_cells_; }
    [[nodiscard]] double rounded_cells() const noexcept { return rounded_cells_; }
    [[nodiscard]] double full_time_s() const noexcept { return full_time_s_; }  // NaN before
    [[nodiscard]] std::int64_t pressure_cycles() const noexcept { return pressure_cycles_; }
    [[nodiscard]] std::int64_t pressure_solutions() const noexcept { return pressure_solutions_; }
    [[nodiscard]] std::size_t bytes() const;

private:
    using Index = PressureSystem::Index;
    using Vector = std::array<double, 3>;
    // Cells in a row along z, up to the one before `end`.
    struct Run {
        Index begin;
        Index end;
        Index region;
    };
    // An open cell that an inlet feeds through one of its faces.
    struct Feed {
        Index cell;
        Index face;
        std::size_t axis;
        double sign;  // +1: through the low face
        Index region;
    };
    struct Plane {
        Vector normal;  // toward the air, length 1
        double depth;   // of the cell center below the plane, in voxels
        bool capped;
    };
    // A face between a cell with a pressure and one without.
    struct AirFace {
        Index unknown;
        Index face;
        Index there;  // the cell without a pressure
        std::uint8_t axis;
        std::int8_t side;  // of the cell with a pressure
        double weight;
    };

    [[nodiscard]] bool is_open(Index c) const { return (flags_[c] & kOpen) != 0; }
    [[nodiscard]] bool is_fluid(Index c) const { return (flags_[c] & (kOpen | kInlet)) != 0; }
    [[nodiscard]] bool is_dynamic(std::size_t a, Index c) const {
        return (flags_[c] & (kDynamic << a)) != 0;
    }
    [[nodiscard]] bool is_blocked(std::size_t a, Index c) const {
        return (flags_[c] & (kBlocked << a)) != 0;
    }
    [[nodiscard]] bool is_known(std::size_t a, Index c) const {
        return (known_[c] & (1U << a)) != 0;
    }
    [[nodiscard]] double net_outflow(Index c) const {
        double total = 0.0;
        for (std::size_t a = 0; a < 3; ++a) {
            total += u_[a][c + s_[a]] - u_[a][c];
        }
        return total;
    }

    static std::vector<Run> connect(std::vector<std::vector<Run>>& parts,
                                    const std::array<Index, 3>& steps, Index& regions);
    void set_faces();
    void shut_regions(const std::vector<std::uint8_t>& which);
    void find_band(ThreadTeam& team);
    double throughflow(ThreadTeam& team) const;
    double step_limit(ThreadTeam& team) const;
    double time_until_full(ThreadTeam& team);
    void step(ThreadTeam& team, double step_s);

    void add_gravity_and_advection(ThreadTeam& team, double kick_s);
    [[nodiscard]] Vector normal_of(Index c, bool& exists) const;
    [[nodiscard]] double beside_wall(Index c, const std::array<int, 3>& offset) const;
    void find_planes(ThreadTeam& team);
    [[nodiscard]] double depth(Index c) const;
    [[nodiscard]] double closing_share(double step_s, double speed) const;
    void project(ThreadTeam& team, double kick_s, double step_s);
    void solve_pressure(ThreadTeam& team, double kick_s, double step_s, double share);
    void find_air_faces(ThreadTeam& team);
    void balance_closed_regions(ThreadTeam& team, double step_s, double share);
    void extrapolate(ThreadTeam& team);
    void move_metal(ThreadTeam& team, double step_s);
    void find_flux(ThreadTeam& team, std::size_t a, double c0);
    [[nodiscard]] double slab(Index c, std::size_t a, int side, double depth) const;
    void settle(ThreadTeam& team);
    bool settle_once(ThreadTeam& team, double sign);

    // Calls work(block, begin, end) for blocks of the band.
    template <typename Work>
    void in_band(ThreadTeam& team, const Work& work) const {
        for_items(team, band_.size(), work);
    }

    static constexpr unsigned kOpen = 1;
    static constexpr unsigned kInlet = 2;
    static constexpr unsigned kDynamic = 4;   // and the next two bits: the faces along y and z
    static constexpr unsigned kBlocked = 32;  // the same: three more bits

    FillingNumbers numbers_;
    std::array<std::size_t, 3> inner_;
    std::array<std::size_t, 3> shape_;  // with two layers of solid cells on every side
    std::array<Index, 3> s_{};
    double dx_;
    Vector g_;
    double pull_;
    Vector inlet_velocity_;
    double inlet_stop_time_s_;

    double time_s_ = 0.0;
    std::int64_t steps_ = 0;
    double last_step_s_ = 0.0;
    double inflow_cells_ = 0.0;
    double rounded_cells_ = 0.0;
    double full_time_s_ = std::numeric_limits<double>::quiet_NaN();
    std::int64_t pressure_cycles_ = 0;
    std::int64_t pressure_solutions_ = 0;

    std::vector<std::uint8_t> flags_;
    std::vector<Index> places_;    // cells that are fluid or have such a cell on the low side
    std::vector<Run> open_runs_;   // of the regions that an inlet feeds
    std::vector<Feed> feeds_;
    std::vector<double> region_cells_;     // of each region that an inlet feeds
    std::vector<std::uint8_t> shut_;       // the same: whether its inlets are closed
    bool inlet_open_ = false;

    std::array<std::vector<double>, 3> u_;
    std::vector<double> fill_;
    std::vector<double> pressure_;  // over density
    std::vector<double> flux_;      // 0 outside the band
    std::vector<std::uint8_t> known_;
    std::vector<std::uint8_t> solved_;
    std::vector<std::uint8_t> mark_;    // layers around the liquid
    std::vector<Index> band_;           // places near the liquid, now or in the last step
    std::vector<double> changed_;       // new velocities, three for each cell of the band
    std::vector<Index> plane_number_;   // by cell; kNone without a plane
    std::vector<Plane> planes_;
    std::vector<Index> plane_cells_;
    std::vector<std::uint8_t> filled_;  // cells that get full in this step
    bool any_filled_ = false;
    std::vector<std::vector<AirFace>> air_faces_;  // of each block of unknowns
    std::vector<double> goal_;          // of each unknown: the liquid to lose, in cells
    std::vector<double> solution_;
    std::vector<Run> closed_runs_;      // of the regions without a surface
    std::vector<Index> pins_;           // the cell of each such region where the pressure is 0
    PressureSystem system_;
};

}  // namespace mrfoundry::native
