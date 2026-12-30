// The pieces of triangles in the columns of a voxel grid, for the volume fractions of mrf-mesh.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace mrfoundry::native {

// `count` triangles, each with the grid column it is clipped to, in voxel units.
struct ColumnTriangles {
    const double* corners;         // 9 values per triangle: x, y, z of its corners
    const std::int64_t* column_x;  // the column [i, i + 1] along x
    const std::int64_t* column_y;
    std::size_t count;
};

// The pieces that reach into their column, in the order of the triangles. x and y of their corners
// are relative to the column, which is [0, 1] x [0, 1] then.
class ColumnPieces {
public:
    // A piece lies at a side when all its corners are within `band_x` or `band_y` of the same side
    // plane of the column.
    ColumnPieces(const ColumnTriangles& triangles, double band_x, double band_y);

    std::size_t size() const { return triangle_.size(); }
    const std::vector<std::int64_t>& triangle() const { return triangle_; }
    const std::vector<double>& lowest() const { return lowest_; }
    const std::vector<double>& highest() const { return highest_; }
    const std::vector<unsigned char>& at_side() const { return at_side_; }

    // For every piece, the signed area of its projection along z and the integral of
    // z - reference over it. The arrays have one value per piece.
    void area_and_moment(const double* reference, double* area, double* moment) const;

    // For every i, the integral of z - plane[i] over the part of the piece piece[i] below that
    // plane. std::invalid_argument when there is no such piece.
    void moment_below(const std::int64_t* piece, const double* plane, std::size_t count,
                      double* moment) const;

private:
    std::vector<std::array<double, 3>> corners_;  // of all pieces, one after the other
    std::vector<std::size_t> start_;              // of each piece, and the end of the last one
    std::vector<std::int64_t> triangle_;
    std::vector<double> lowest_;
    std::vector<double> highest_;
    std::vector<unsigned char> at_side_;
};

}  // namespace mrfoundry::native
