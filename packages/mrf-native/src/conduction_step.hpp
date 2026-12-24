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
    // `material_ids` holds one value for each cell of the grid, in C order, and is copied.
    // `contact_resistance` is a symmetric matrix over pairs of material IDs, `contact_size` rows
    // of `contact_size` values, infinite for ID 0. Throws std::invalid_argument for anything a
    // step could not compute with.
    ConductionStep(const std::array<std::size_t, 3>& grid_shape, const std::uint8_t* material_ids,
                   const std::array<double, 3>& spacing,
                   const std::vector<MaterialCurves>& materials,
                   std::vector<double> contact_resistance, std::size_t contact_size,
                   const std::vector<OuterFaceGroup>& outer_faces);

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
    // Work arrays of one thread: three planes of cells and a few rows.
    struct Workspace {
        std::vector<double> conductivity_here;
        std::vector<double> conductivity_next;
        std::vector<double> x_heat;
        std::vector<double> contact;
        std::vector<double> x_heat_upper;
        std::vector<double> y_heat_lower;
        std::vector<double> y_heat_upper;
        std::vector<double> z_heat;
        std::vector<double> heat_rate;
    };
    struct Material {
        std::vector<double> node_temperature;
        std::vector<double> node_enthalpy;
        std::vector<double> linear;
        std::vector<double> curvature;  // quadratic / linear
        double lowest_enthalpy = 0.0;   // accepted, rounding included
        double highest_enthalpy = 0.0;
        std::vector<double> conductivity_temperature;
        std::vector<double> conductivity;
        std::vector<double> conductivity_slope;
    };
    struct FaceGroup {
        double area;
        double width;
        double temperature;
        double resistance;
    };
    struct OuterFace {
        std::size_t cell;
        std::size_t group;
    };
    // A row of neighboring cells: the inputs of the heat through their faces.
    struct CellRow {
        const std::uint8_t* material_id;
        const double* conductivity;
        const double* temperature;
    };

    void add_material(const MaterialCurves& curves);
    void add_outer_faces(const std::vector<OuterFaceGroup>& groups);
    [[nodiscard]] Workspace make_workspace() const;
    [[nodiscard]] std::string where(std::size_t cell) const;
    void plane_conductivity(std::size_t x, const double* temperature, double* result) const;
    static double temperature_at(const Material& material, double enthalpy,
                                 std::size_t& segment) noexcept;
    void face_heat(const CellRow& lower, const CellRow& upper, std::size_t axis,
                   std::size_t count, double* contact, double* heat) const;
    std::size_t first_not_finite(const double* values, std::size_t begin, std::size_t end) const;
    std::size_t advance_planes(std::size_t begin, std::size_t end, const OldState& before,
                               const NewState& after, double step_per_volume, Workspace& work,
                               double* plane_heat) const;

    std::array<std::size_t, 3> shape_;
    std::size_t plane_cells_;
    std::size_t cells_;
    std::vector<std::uint8_t> material_ids_;
    double volume_;
    std::array<double, 3> area_;
    std::array<double, 3> half_width_;
    std::array<Material, 256> materials_;  // by material ID; without points if not given
    std::vector<double> contact_resistance_;
    std::size_t contact_size_;
    std::vector<FaceGroup> face_groups_;
    std::vector<OuterFace> outer_faces_;        // by cell, then by group
    std::vector<std::size_t> plane_first_face_;  // of each x, and the end
};

}  // namespace mrfoundry::native
