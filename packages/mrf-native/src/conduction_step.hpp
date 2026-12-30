// One explicit step of heat conduction on a grid of cells, on the volumetric enthalpy.
//
// Plain C++20 without Python: native.cpp binds it. SI units. The scheme and its step limit are
// described in mrfoundry.solid.conduction, the curves H(T) and T(H) in mrfoundry.solid.enthalpy.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace mrfoundry::native {

// The curves of one material. A segment i lies between the points i and i + 1.
struct MaterialCurves {
    std::int64_t material_id = 0;  // 1 to 255; 0 is outside the domain
    // The enthalpy curve: H = node_enthalpy[i] + linear[i] * s + quadratic[i] * s^2 and
    // T linear in s, for s from 0 to 1 across segment i.
    std::vector<double> node_temperature;
    std::vector<double> node_enthalpy;
    std::vector<double> linear;
    std::vector<double> quadratic;
    // How far outside the curve an enthalpy may lie and still count as its end.
    double enthalpy_rounding = 0.0;
    // Thermal conductivity, linear between its points and constant beyond them.
    std::vector<double> conductivity_temperature;
    std::vector<double> conductivity;
};

// Outer faces with one direction, one temperature behind them and one resistance to it.
struct OuterFaceGroup {
    std::vector<std::int64_t> cells;  // flat indices, none twice
    std::int64_t axis = 0;
    double temperature = 0.0;
    double resistance = 0.0;
};

// Faces between two cells along one axis whose contact resistance differs from that of their pair
// of materials.
struct OwnContacts {
    std::vector<std::int64_t> cells;  // flat index of the cell on the lower side, ascending
    std::vector<double> resistance;
};

// Temperature and enthalpy of all cells, in C order. Cells outside the domain may hold anything.
struct OldState {
    const double* enthalpy = nullptr;
    const double* temperature = nullptr;
};
struct NewState {
    double* enthalpy = nullptr;
    double* temperature = nullptr;
};

// Immutable after construction, so any number of threads can use one object at the same time.
class ConductionStep {
public:
    // `material_ids` holds one value for each cell of the grid, in C order, and is not kept.
    // `contact_resistance` is a symmetric matrix over pairs of material IDs, `contact_size` rows
    // of `contact_size` values, infinite for ID 0. `own_contacts` has the faces across x, y and z
    // that have a resistance of their own. Throws std::invalid_argument for anything a step could
    // not compute with.
    ConductionStep(const std::array<std::size_t, 3>& grid_shape, const std::uint8_t* material_ids,
                   const std::array<double, 3>& spacing,
                   const std::vector<MaterialCurves>& materials,
                   std::vector<double> contact_resistance, std::size_t contact_size,
                   const std::vector<OuterFaceGroup>& outer_faces,
                   const std::array<OwnContacts, 3>& own_contacts);

    [[nodiscard]] const std::array<std::size_t, 3>& shape() const noexcept { return shape_; }

    // Computes the state `time_step` after `before` and returns the heat that entered through
    // the outer faces. Neither depends on `threads`. The four arrays must not overlap, except
    // the two of `before`. Throws std::invalid_argument
    // - before anything is written: for `threads` or `time_step` out of range, or a value of
    //   `before` inside the domain that is not finite;
    // - after the step: if an enthalpy left the curve of its material. `after` is then of no use.
    double advance(const OldState& before, const NewState& after, double time_step,
                   std::int64_t threads) const;

private:
    // Work arrays of one thread: a few rows and three planes of cells, or up to seven where the
    // three axes have different cell widths.
    struct Workspace {
        std::vector<double> half_here;  // see half_resistances
        std::vector<double> half_next;
        std::vector<double> x_heat;
        std::vector<double> x_heat_upper;
        std::vector<double> y_heat_lower;
        std::vector<double> y_heat_upper;
        std::vector<double> z_heat;
        std::vector<double> heat_rate;
    };
    // T(H) for low <= H < high: a segment of the curve, or the constant beyond one of its ends.
    struct EnthalpyPiece {
        double low;
        double high;
        double node;  // the enthalpy at s = 0
        double linear;
        double curvature;  // quadratic / linear
        double left;       // the temperature at s = 0
        double right;      // and at s = 1
    };
    // k(T) for low <= T < high: a segment of the table, or the constant beyond one of its ends.
    struct ConductivityPiece {
        double low;
        double high;
        double node;
        double slope;
        double value;  // the conductivity at the node
    };
    // The pieces of a curve are in rising order, each starts where the one before it ends.
    struct Material {
        std::vector<EnthalpyPiece> temperature;
        std::vector<ConductivityPiece> conductivity;
    };
    struct FaceGroup {
        std::size_t axis;
        double temperature;
        double resistance;
    };
    struct OuterFace {
        std::size_t cell;
        std::size_t group;
    };
    // A face with a contact resistance of its own: from cell z of a row to the next one along the
    // axis.
    struct OwnContact {
        std::size_t z;
        double resistance;
    };
    // Neighboring cells of one material in a row, up to the cell before `end`.
    struct Run {
        std::size_t end;
        std::uint8_t material_id;
    };
    // The inputs of the heat through the faces of a row of cells.
    struct CellRow {
        const Run* runs;
        const double* half_resistance;
        const double* temperature;
    };

    void add_material(const MaterialCurves& curves);
    void add_rows(const std::uint8_t* material_ids);
    void add_outer_faces(const std::vector<OuterFaceGroup>& groups);
    void add_own_contacts(std::size_t axis, const OwnContacts& contacts);
    void heat_through_own_contacts(std::size_t row, std::size_t axis, const CellRow& lower,
                                   const CellRow& upper, double* heat) const;
    [[nodiscard]] Workspace make_workspace() const;
    [[nodiscard]] std::string where(std::size_t cell) const;
    [[nodiscard]] std::uint8_t material_id_at(std::size_t cell) const;
    [[nodiscard]] double contact(const Run& lower, const Run& upper) const {
        return contact_resistance_[lower.material_id * contact_size_ + upper.material_id];
    }
    std::size_t first_not_finite(const double* values, std::size_t begin_row,
                                 std::size_t end_row) const;
    void half_resistances(std::size_t x, const double* temperature, double* result) const;
    void heat_between_rows(const CellRow& lower, const CellRow& upper, std::size_t axis,
                           double* heat) const;
    void heat_within_row(const CellRow& row, double* heat) const;
    std::size_t row_temperatures(std::size_t row, double* enthalpy, double* temperature) const;
    std::size_t advance_planes(std::size_t begin, std::size_t end, const OldState& before,
                               const NewState& after, double step_per_volume, Workspace& work,
                               double* plane_heat) const;

    std::array<std::size_t, 3> shape_;
    std::size_t plane_cells_;
    std::size_t cells_;
    std::vector<Run> runs_;                   // of all rows along z, one row after the other
    std::vector<std::size_t> row_first_run_;  // of each row, and the end
    double volume_;
    std::array<double, 3> area_;
    std::vector<double> half_widths_;      // the different ones of the three axes
    std::array<std::size_t, 3> width_of_;  // the index of each axis in half_widths_
    std::array<Material, 256> materials_;  // by material ID; without pieces if not given
    std::vector<double> contact_resistance_;
    std::size_t contact_size_;
    std::vector<FaceGroup> face_groups_;
    std::vector<OuterFace> outer_faces_;         // by cell, then by group
    std::vector<std::size_t> plane_first_face_;  // of each x, and the end
    // For each axis, by row and then by z; and the first one of each row, and the end. The latter
    // is empty for an axis without such faces.
    std::array<std::vector<OwnContact>, 3> own_contacts_;
    std::array<std::vector<std::size_t>, 3> row_first_contact_;
};

}  // namespace mrfoundry::native
