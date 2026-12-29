// The pieces of triangles in the columns of a voxel grid.
//
// The method is in `mrfoundry.mesh.volume_fractions` ("Method: column clipping"). It was written
// with NumPy first, and every value here is computed by the same operations in the same order, so
// the bits are the same. `test_column_pieces.py` keeps the NumPy version and compares.
//
// Rounding: as in triangle_bvh.cpp, a multiplication and an addition must not be fused. That is
// off by CMakeLists.txt for GCC and Clang, and by the pragma below for MSVC.

#include "column_pieces.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <string>

#if defined(_MSC_VER)
#pragma fp_contract(off)
#endif

namespace mrfoundry::native {

namespace {

using Corner = std::array<double, 3>;

// Clipping gives at most two corners for each one, whatever the values are: three corners after
// the four side planes and one grid plane are at most 3 * 2^5. A convex piece has at most 8.
constexpr std::size_t kMaxCorners = 96;

struct Polygon {
    std::array<Corner, kMaxCorners> corners;
    std::size_t count = 0;

    void push(const Corner& corner) { corners[count++] = corner; }
};

// Clips a polygon to coordinate <= bound (`below`) or >= bound (Sutherland-Hodgman). A new corner
// lies within the box of the edge it cuts, and exactly on the plane.
void clip(const Corner* corners, std::size_t count, std::size_t axis, double bound, bool below,
          Polygon& out) {
    out.count = 0;
    const double sign = below ? 1.0 : -1.0;
    for (std::size_t i = 0; i < count; ++i) {
        const Corner& c = corners[i];
        const Corner& d = corners[i + 1 < count ? i + 1 : 0];
        const double beyond_c = sign * (c[axis] - bound);
        const double beyond_d = sign * (d[axis] - bound);
        if (beyond_c <= 0.0) {
            out.push(c);
        }
        if ((beyond_c <= 0.0) != (beyond_d <= 0.0)) {
            const double t = beyond_c / (beyond_c - beyond_d);
            Corner point;
            for (std::size_t j = 0; j < 3; ++j) {
                const double value = c[j] + t * (d[j] - c[j]);
                point[j] = std::min(std::max(value, std::min(c[j], d[j])), std::max(c[j], d[j]));
            }
            point[axis] = bound;
            out.push(point);
        }
    }
}

struct AreaAndMoment {
    double area = 0.0;
    double moment = 0.0;
};

// From the fan of triangles over the corners: z is linear over a piece.
AreaAndMoment integrate(const Corner* corners, std::size_t count, double reference) {
    AreaAndMoment result;
    for (std::size_t i = 1; i + 1 < count; ++i) {
        const Corner& a = corners[0];
        const Corner& b = corners[i];
        const Corner& c = corners[i + 1];
        const double twice = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]);
        result.area += 0.5 * twice;
        result.moment +=
            twice * ((a[2] - reference) + (b[2] - reference) + (c[2] - reference)) / 6.0;
    }
    return result;
}

// Whether all corners lie within the band of one side plane of the column.
bool lies_at_side(const Polygon& piece, const std::array<double, 2>& band) {
    for (std::size_t axis = 0; axis < 2; ++axis) {
        for (const double bound : {0.0, 1.0}) {
            bool all = true;
            for (std::size_t i = 0; i < piece.count && all; ++i) {
                all = std::abs(piece.corners[i][axis] - bound) <= band[axis];
            }
            if (all) {
                return true;
            }
        }
    }
    return false;
}

}  // namespace

ColumnPieces::ColumnPieces(const ColumnTriangles& triangles, double band_x, double band_y) {
    start_.push_back(0);
    Polygon piece;
    Polygon other;
    for (std::size_t row = 0; row < triangles.count; ++row) {
        const double* values = triangles.corners + 9 * row;
        piece.count = 0;
        for (std::size_t i = 0; i < 3; ++i, values += 3) {
            piece.push({values[0] - static_cast<double>(triangles.column_x[row]),
                        values[1] - static_cast<double>(triangles.column_y[row]), values[2]});
        }
        clip(piece.corners.data(), piece.count, 0, 0.0, false, other);
        clip(other.corners.data(), other.count, 0, 1.0, true, piece);
        clip(piece.corners.data(), piece.count, 1, 0.0, false, other);
        clip(other.corners.data(), other.count, 1, 1.0, true, piece);
        // A piece that lies in one side plane of the column does not reach into its cells.
        if (piece.count == 0 || lies_at_side(piece, {0.0, 0.0})) {
            continue;
        }
        double low = std::numeric_limits<double>::infinity();
        double high = -std::numeric_limits<double>::infinity();
        for (std::size_t i = 0; i < piece.count; ++i) {
            low = std::min(low, piece.corners[i][2]);
            high = std::max(high, piece.corners[i][2]);
        }
        corners_.insert(corners_.end(), piece.corners.begin(),
                        piece.corners.begin() + static_cast<std::ptrdiff_t>(piece.count));
        start_.push_back(corners_.size());
        triangle_.push_back(static_cast<std::int64_t>(row));
        lowest_.push_back(low);
        highest_.push_back(high);
        at_side_.push_back(lies_at_side(piece, {band_x, band_y}) ? 1 : 0);
    }
}

void ColumnPieces::area_and_moment(const double* reference, double* area, double* moment) const {
    for (std::size_t i = 0; i < size(); ++i) {
        const AreaAndMoment result =
            integrate(corners_.data() + start_[i], start_[i + 1] - start_[i], reference[i]);
        area[i] = result.area;
        moment[i] = result.moment;
    }
}

void ColumnPieces::moment_below(const std::int64_t* piece, const double* plane, std::size_t count,
                                double* moment) const {
    Polygon part;
    for (std::size_t i = 0; i < count; ++i) {
        if (piece[i] < 0 || static_cast<std::uint64_t>(piece[i]) >= size()) {
            throw std::invalid_argument("there is no piece " + std::to_string(piece[i]) + " of " +
                                        std::to_string(size()));
        }
        const auto index = static_cast<std::size_t>(piece[i]);
        clip(corners_.data() + start_[index], start_[index + 1] - start_[index], 2, plane[i], true,
             part);
        moment[i] = integrate(part.corners.data(), part.count, plane[i]).moment;
    }
}

}  // namespace mrfoundry::native
