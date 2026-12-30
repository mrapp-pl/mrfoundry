// Exact nearest-triangle query: a bounding box tree over the triangles of a mesh.
//
// Plain C++20 without Python: native.cpp binds it. Lengths are in meters.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

namespace mrfoundry::native {

using Vec3 = std::array<double, 3>;

// Coordinates are accepted when they are zero or when the largest magnitude is in this range (in
// meters; a mesh far outside it is not a mesh of anything). Squares and products of two lengths
// then neither overflow nor lose their leading digits to underflow. A limit of the arithmetic,
// not a physical constant.
inline constexpr double kMaxCoordinate = 0x1p+240;
inline constexpr double kMinMeshScale = 0x1p-240;

// Read-only view of `count` points in a strided float64 array. Values are copied out with
// memcpy, so the data does not have to be aligned.
struct PointView {
    const std::byte* data = nullptr;
    std::size_t count = 0;
    std::ptrdiff_t row_stride_bytes = 0;
    std::ptrdiff_t column_stride_bytes = 0;

    [[nodiscard]] Vec3 operator[](std::size_t row) const noexcept {
        Vec3 point{};
        const std::byte* start = data + static_cast<std::ptrdiff_t>(row) * row_stride_bytes;
        for (std::size_t axis = 0; axis < 3; ++axis) {
            std::memcpy(&point[axis],
                        start + static_cast<std::ptrdiff_t>(axis) * column_stride_bytes,
                        sizeof(double));
        }
        return point;
    }
};

struct Box {
    Vec3 lo;
    Vec3 hi;
};

// One triangle, prepared for the distance computation (see prepare_triangle).
struct Triangle {
    // The vertices in lexicographic order of their coordinates, not in face order.
    std::array<Vec3, 3> vertex;
    // 1 / squared length of the edges 0-1, 0-2 and 1-2; 0 for an edge without a length.
    std::array<double, 3> inverse_length_sq;
    // The triangle in the frame of its longest edge f (from o to the other end) and its height
    // h (perpendicular to f): the third vertex is o + foot * f + h.
    Vec3 height;
    double foot;
    double inverse_height_sq;  // 0 for a triangle without a height
    std::int32_t base_edge;    // which edge is f, as an index into inverse_length_sq
    std::int32_t id;           // row of the triangle in the caller's face array
};

struct Node {
    Box box;
    // Up to rounding (slab_margin), the triangles of the node also lie in the slab
    // low <= normal . x <= high. The normal is the mean normal of the triangles, a little shorter
    // than 1, or 0 where their sum has no usable length. Where the surface is oblique to the
    // axes the slab is much thinner than the box.
    Vec3 normal;
    double low;
    double high;
    // Leaf: triangles_[first] to triangles_[first + count - 1]. Inner node (count == 0): the
    // children are nodes_[first] and nodes_[first + 1].
    std::int32_t first;
    std::int32_t count;
};

// The cells of a grid: C order, z fastest.
struct GridView {
    const bool* mask = nullptr;
    std::array<std::size_t, 3> shape{};
    std::array<const double*, 3> center{};  // the coordinates of the centers on each axis
};

// The cells from `begin` up to, but not including, `end`.
struct Cells {
    std::array<std::size_t, 3> begin;
    std::array<std::size_t, 3> end;
};

struct Search;  // the best triangle so far of one query point

// Immutable after construction, so any number of threads can query one tree at the same time.
class TriangleBvh {
public:
    // Throws std::invalid_argument for an empty mesh, a face index outside the vertices, or
    // coordinates that are not finite or outside the range above.
    TriangleBvh(const std::vector<Vec3>& vertices,
                const std::vector<std::array<std::int32_t, 3>>& faces);

    [[nodiscard]] std::size_t triangle_count() const noexcept { return triangles_.size(); }

    // For every point, writes the distance to the nearest triangle and the id of that triangle:
    // the lowest id among the triangles with the smallest computed distance. The result does not
    // depend on `threads`. Throws std::invalid_argument for a point that is not finite or
    // farther than kMaxCoordinate from the origin, or for `threads` outside 1..kMaxThreads
    // (parallel_blocks.hpp); the output arrays then hold no result.
    void nearest(const PointView& points, std::int64_t threads, double* distance,
                 std::int32_t* triangle) const;

    // The same answer for the voxel centers of a grid: the point of the cell (i, j, k) is
    // (x[i], y[j], z[k]). Writes the cells with `mask` only. The distance is rounded to float32
    // once, and is at least `least_m`.
    void nearest_in_grid(const GridView& grid, std::int64_t threads, float least_m,
                         float* distance, std::int32_t* triangle) const;

private:
    struct Tile;

    // Goes through the tree from the root for the best triangle of `search`.
    void search_tree(Search& search) const noexcept;
    bool collect(const Vec3& center, double reach, Tile& tile) const;
    bool nearest_in_tile(const GridView& grid, const Cells& cells, float least_m, Tile& tile,
                         float* distance, std::int32_t* triangle) const;
    void nearest_in_rows(const GridView& grid, const Cells& cells, float least_m,
                         std::size_t start, float* distance,
                         std::int32_t* triangle) const noexcept;

    void nearest_block(const PointView& points, std::size_t begin, std::size_t end,
                       double* distance, std::int32_t* triangle) const noexcept;

    std::vector<Triangle> triangles_;
    std::vector<Node> nodes_;
    double scale_ = 0.0;  // largest absolute coordinate of the vertices
};

}  // namespace mrfoundry::native
