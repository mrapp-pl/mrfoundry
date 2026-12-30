// The bounding box tree and the distance computation of triangle_bvh.hpp.
//
// Method, in our own words. Every node of a binary tree holds an axis-aligned box around its
// triangles. A query walks down the tree, nearer child first, keeps the best triangle found so
// far, and skips a node when its box, or the slab around its triangles, is farther away than that
// triangle. What makes the result exact, and independent of the shape of the tree and of the
// number of threads:
//
// 1. The computed distance d(p, T) is a function of the point and of the triangle alone.
// 2. The answer is the smallest pair (d(p, T), id of T) over all triangles T. Such a minimum does
//    not depend on the order in which the triangles are visited.
// 3. A node is skipped only when d(p, T) > best for every T in it (proofs at prune_limit_sq and
//    slab_margin), so neither a nearer triangle nor a tie with a lower id is ever lost.
//
// The slab is for curved surfaces. The box of a small triangle that is oblique to the axes reaches
// out of the surface by about the size of the triangle, so the boxes of many triangles around the
// nearest one come closer than that one. The slab is as thin as the part of the surface in the
// node is flat. It does not help on a flat face: there the slab of every triangle is as far away
// as the nearest one.
//
// Rounding. The code needs IEEE 754 binary64 arithmetic rounded to nearest, without
// value-changing optimizations. One of these is on by default in some compilers: fusing a
// multiplication and an addition into one operation (FMA) where the target has it. The accuracy
// of d would not suffer, but point 1 would: the compiler may fuse in one inlined copy of the
// formula and not in another, and the last bit of d would depend on the path through the tree.
// So fusing is off for this file: by CMakeLists.txt for GCC and Clang, and by the pragma below
// for MSVC. Every compiler then does the same operations and gets the same bits.

#include "triangle_bvh.hpp"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>

#include "parallel_blocks.hpp"

#if defined(__FAST_MATH__) || defined(_M_FP_FAST)
#error "triangle_bvh.cpp relies on IEEE 754 arithmetic; do not build it with fast-math"
#endif

#if defined(_MSC_VER)
#pragma fp_contract(off)
#endif

namespace mrfoundry::native {

namespace {

static_assert(std::numeric_limits<double>::is_iec559);
static_assert(FLT_EVAL_METHOD == 0, "double expressions must be evaluated in double");

constexpr double kInfinity = std::numeric_limits<double>::infinity();

// Squared lengths below this are treated as zero: the edge or the height is then shorter than
// 2^-500 m. Its reciprocal is still finite.
constexpr double kMinLengthSq = 0x1p-1000;

// Settings of the tree and of the work split. They change the speed, never the result.
constexpr std::size_t kMaxLeafTriangles = 4;
constexpr std::size_t kBlockPoints = 1024;
constexpr std::size_t kTileCells = 8;           // of a tile, along each axis
constexpr std::size_t kRowCells = 64;           // along z, of the tiles that one thread takes at once
constexpr std::size_t kFewestVoxels = 32;       // in a tile with a list
constexpr std::size_t kMostNearTriangles = 64;  // in a list

// Every split halves the triangle count (rounded up), and there are fewer than 2^31 triangles,
// so no path in the tree has more than 31 inner nodes. A traversal puts at most one node per
// level aside.
constexpr std::size_t kMaxDepth = 32;

Vec3 difference(const Vec3& u, const Vec3& v) noexcept {
    return {u[0] - v[0], u[1] - v[1], u[2] - v[2]};
}

Vec3 sum(const Vec3& u, const Vec3& v) noexcept {
    return {u[0] + v[0], u[1] + v[1], u[2] + v[2]};
}

Vec3 cross(const Vec3& u, const Vec3& v) noexcept {
    return {u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]};
}

double dot(const Vec3& u, const Vec3& v) noexcept {
    return u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
}

double inverse_or_zero(double length_sq) noexcept {
    return length_sq >= kMinLengthSq ? 1.0 / length_sq : 0.0;
}

// Ends of the edges as positions in Triangle::vertex, and the vertex opposite to each edge.
struct Edge {
    std::size_t start;
    std::size_t end;
    std::size_t opposite;
};
constexpr std::array<Edge, 3> kEdges{{{0, 1, 2}, {0, 2, 1}, {1, 2, 0}}};

// Sorting the vertices makes d independent of the vertex order of the face, and gives an edge or
// a vertex that several triangles share the same distance, to the last bit, in each of them.
Triangle prepare_triangle(std::array<Vec3, 3> vertex, std::int32_t id) noexcept {
    std::sort(vertex.begin(), vertex.end());
    Triangle triangle{};
    triangle.vertex = vertex;
    triangle.id = id;
    double longest_sq = -1.0;
    for (std::size_t i = 0; i < kEdges.size(); ++i) {
        const Vec3 edge = difference(vertex[kEdges[i].end], vertex[kEdges[i].start]);
        const double length_sq = dot(edge, edge);
        triangle.inverse_length_sq[i] = inverse_or_zero(length_sq);
        if (length_sq > longest_sq) {
            longest_sq = length_sq;
            triangle.base_edge = static_cast<std::int32_t>(i);
        }
    }

    const auto base = static_cast<std::size_t>(triangle.base_edge);
    const Vec3& origin = vertex[kEdges[base].start];
    const Vec3 f = difference(vertex[kEdges[base].end], origin);
    const Vec3 g = difference(vertex[kEdges[base].opposite], origin);
    triangle.foot = dot(g, f) * triangle.inverse_length_sq[base];
    for (std::size_t axis = 0; axis < 3; ++axis) {
        triangle.height[axis] = g[axis] - triangle.foot * f[axis];
    }
    // In a thin triangle the subtraction cancels, and what is left is not perpendicular to f any
    // more. Removing the rest along f once more repairs that.
    const double rest = dot(triangle.height, f) * triangle.inverse_length_sq[base];
    for (std::size_t axis = 0; axis < 3; ++axis) {
        triangle.height[axis] -= rest * f[axis];
    }
    triangle.inverse_height_sq = inverse_or_zero(dot(triangle.height, triangle.height));
    return triangle;
}

Box triangle_box(const Triangle& triangle) noexcept {
    const auto& [a, b, c] = triangle.vertex;
    Box box{};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        box.lo[axis] = std::min(std::min(a[axis], b[axis]), c[axis]);
        box.hi[axis] = std::max(std::max(a[axis], b[axis]), c[axis]);
    }
    return box;
}

// Squared distance from a point to a box, 0 inside the box.
double box_distance_sq(const Vec3& point, const Box& box) noexcept {
    Vec3 gap{};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        gap[axis] =
            std::max(std::max(box.lo[axis] - point[axis], point[axis] - box.hi[axis]), 0.0);
    }
    return dot(gap, gap);
}

// Squared distance from a point to a triangle, before the correction in Search::visit.
//
// The nearest point of a triangle is a vertex, or the foot of the perpendicular on an edge, or
// the foot of the perpendicular on the plane. The result is the smallest of the distances to
// those of the seven candidates that lie on the triangle. A candidate on the triangle is never
// nearer than the nearest point, so taking one too many does no harm, and nothing has to decide
// which candidate is the right one.
//
// Accuracy, with e = 2^-53 and s = distance + longest edge. Each difference point - vertex and
// each edge vector is one rounding away from the exact one, so it is off by at most e * s. The
// feet are computed along an edge, and along the height that prepare_triangle made perpendicular
// to the longest edge, so a thin triangle has no small denominator that would amplify the
// roundings: each foot is off by a small multiple of e * s, and so is the distance. An edge
// without a length contributes only its ends, and a triangle without a height only its edges and
// vertices. Lengths below about 2^-500 m vanish in the squares.
double raw_distance_sq(const Vec3& point, const Triangle& triangle) noexcept {
    const std::array<Vec3, 3> from{difference(point, triangle.vertex[0]),
                                   difference(point, triangle.vertex[1]),
                                   difference(point, triangle.vertex[2])};
    double nearest_sq =
        std::min(std::min(dot(from[0], from[0]), dot(from[1], from[1])), dot(from[2], from[2]));

    std::array<double, 3> along{};
    for (std::size_t i = 0; i < kEdges.size(); ++i) {
        const Vec3& u = from[kEdges[i].start];
        const Vec3 edge =
            difference(triangle.vertex[kEdges[i].end], triangle.vertex[kEdges[i].start]);
        along[i] = dot(u, edge) * triangle.inverse_length_sq[i];
        if (along[i] > 0.0 && along[i] < 1.0) {
            const Vec3 rest{u[0] - along[i] * edge[0], u[1] - along[i] * edge[1],
                            u[2] - along[i] * edge[2]};
            nearest_sq = std::min(nearest_sq, dot(rest, rest));
        }
    }

    // The foot on the plane is o + t * f + v * h = o + w * f + v * g with w = t - v * foot, where
    // g is the third vertex relative to o. It lies in the triangle when v, w >= 0 and
    // v + w <= 1. Every comparison is false for a NaN, which can only come from an infinite v.
    const auto base = static_cast<std::size_t>(triangle.base_edge);
    const Vec3& u = from[kEdges[base].start];
    const Vec3& h = triangle.height;
    const double t = along[base];
    const double v = dot(u, h) * triangle.inverse_height_sq;
    const double w = t - v * triangle.foot;
    if (v >= 0.0 && w >= 0.0 && v + w <= 1.0) {
        const Vec3 f = difference(triangle.vertex[kEdges[base].end],
                                  triangle.vertex[kEdges[base].start]);
        const Vec3 rest{u[0] - t * f[0] - v * h[0], u[1] - t * f[1] - v * h[1],
                        u[2] - t * f[2] - v * h[2]};
        nearest_sq = std::min(nearest_sq, dot(rest, rest));
    }
    return nearest_sq;
}

// A box or a triangle whose computed squared distance is above this limit is farther away than
// `best`, the computed distance of some triangle.
//
// Claim: if box_distance_sq(p, N) > prune_limit_sq(best), then d(p, T) > best for every triangle
// T in the node N.
//
// Proof. Let e = 2^-53, and let B be the box of T.
// (a) B lies in the box of N, so each of the three gaps of N is at most the gap of B, before and
//     after rounding, because rounding to nearest never reverses an order. The gaps are not
//     negative, so the same goes for their squares and the sums of these. Hence
//     box_distance_sq(p, B) >= box_distance_sq(p, N), as computed.
// (b) Search::visit defines d(p, T) as the rounded square root of a number that is at least
//     box_distance_sq(p, B), so d(p, T)^2 >= box_distance_sq(p, B) * (1 - e)^2.
// (c) The limit below is at least best^2 * (1 + 2^-48) * (1 - e)^3, because it has three roundings
//     and the constant 1 + 2^-48 is exact. Where best^2 underflows, the term 2^-1000 is much
//     larger than what is lost.
// Together, a node above the limit has d(p, T)^2 > best^2 * (1 + 2^-48) * (1 - e)^5 > best^2,
// because 2^-48 = 32 * e is larger than 5 * e. The margin is needed: without it, the rounded
// square root alone could make a tie look farther away.
//
// The same limit applies to the squared distance of a single triangle, by step (b) alone. The
// comparison must be ">" and not ">=", so that a tie with a lower id is still visited.
double prune_limit_sq(double best) noexcept {
    return best * best * (1.0 + 0x1p-48) + 0x1p-1000;
}

double largest_coordinate(const Vec3& position) noexcept {
    return std::max(std::max(std::abs(position[0]), std::abs(position[1])), std::abs(position[2]));
}

// How much farther away than `best` a slab must be before its triangles are skipped. `scale` is
// the largest absolute coordinate of the vertices.
//
// Claim: if the computed distance of the point to the slab of a node N is above the rounded sum
// best + slab_margin, then d(p, T) > best for every triangle T in N.
//
// Proof. Let e = 2^-53, let S be the sum of `scale` and the largest absolute coordinate of the
// point, and let D be the exact distance from p to T.
// (a) The normal n has a length of at most 1, so |n . p - n . x| <= D for the nearest point x of T,
//     and n . x lies between the smallest and the largest n . vertex of T. With exact arithmetic
//     the distance to the slab is therefore at most D.
// (b) Each computed product n . p, n . vertex has an error below 8 * e * S, and the subtraction one
//     below 4 * e * S. So the computed distance to the slab is at most D + 20 * e * S.
// (c) d(p, T) is at least D minus a small multiple of e * s, where s <= 8 * S (accuracy at
//     raw_distance_sq). That holds for thin triangles too: a foot on the plane can be far off, but
//     it is used only where its computed coordinates lie in the triangle, so it is the distance to
//     a point of T, up to rounding. An edge or a height that is left out, and the distance to the
//     box as the lower bound, can only make d larger.
// (d) best <= 4 * S, so the rounded sum is at least best + slab_margin - 5 * e * S.
// Together d(p, T) > best + slab_margin - k * e * S, where k is some hundreds at most. The margin
// is 2^-40 * S = 8192 * e * S. It costs nothing: it is far below the size of any triangle that
// matters. What vanishes in the squares, lengths below 2^-500 m, is far below the margin too: a
// mesh with a slab has scale >= 2^-240 m, and where all normals are 0, every slab is at the
// distance 0.
double slab_margin(const Vec3& point, double scale) noexcept {
    return 0x1p-40 * (scale + largest_coordinate(point));
}

void check_coordinates(const Vec3& position, const char* what, std::size_t row) {
    for (const double x : position) {
        if (!(std::abs(x) <= kMaxCoordinate)) {
            throw std::invalid_argument(
                std::string(what) + " row " + std::to_string(row) +
                (std::isfinite(x) ? " has a coordinate larger than 2^240 m" : " is not finite"));
        }
    }
}

}  // namespace

// The best triangle so far of one query point.
struct Search {
    Vec3 point;
    double margin;
    double best = kInfinity;
    double limit_sq = kInfinity;
    double slab_limit = kInfinity;
    std::int32_t id = -1;
    std::size_t position = 0;

    [[nodiscard]] bool can_skip(const Node& node) const noexcept {
        const double along = dot(node.normal, point);
        return along - node.high > slab_limit || node.low - along > slab_limit;
    }

    void visit(const Triangle& triangle, std::size_t at) noexcept {
        const double lower_sq = box_distance_sq(point, triangle_box(triangle));
        if (lower_sq > limit_sq) {
            return;
        }
        // No triangle is nearer than its own box. Where rounding says otherwise, the box is
        // right: this is what makes the pruning exact (step b of the proof).
        const double distance_sq = std::max(raw_distance_sq(point, triangle), lower_sq);
        if (distance_sq > limit_sq) {
            return;
        }
        const double distance = std::sqrt(distance_sq);
        if (distance < best) {
            best = distance;
            limit_sq = prune_limit_sq(best);
            slab_limit = best + margin;
        } else if (!(distance == best && triangle.id < id)) {
            return;
        }
        id = triangle.id;
        position = at;
    }
};

TriangleBvh::TriangleBvh(const std::vector<Vec3>& vertices,
                         const std::vector<std::array<std::int32_t, 3>>& faces) {
    const std::size_t count = faces.size();
    if (count == 0) {
        throw std::invalid_argument("faces must have at least one row");
    }
    if (count > static_cast<std::size_t>(std::numeric_limits<std::int32_t>::max())) {
        throw std::invalid_argument("faces has more rows than a 32-bit index can count");
    }
    for (std::size_t i = 0; i < vertices.size(); ++i) {
        check_coordinates(vertices[i], "vertices_m", i);
        scale_ = std::max(scale_, largest_coordinate(vertices[i]));
    }
    if (scale_ > 0.0 && scale_ < kMinMeshScale) {
        throw std::invalid_argument(
            "vertices_m has no coordinate of at least 2^-240 m; squared lengths would underflow");
    }
    for (std::size_t i = 0; i < count; ++i) {
        for (const std::int32_t index : faces[i]) {
            if (index < 0 || static_cast<std::size_t>(index) >= vertices.size()) {
                throw std::invalid_argument("faces row " + std::to_string(i) + " has the index " +
                                            std::to_string(index) + ", but there are " +
                                            std::to_string(vertices.size()) + " vertices");
            }
        }
    }

    const auto corners = [&](std::int32_t id) -> std::array<Vec3, 3> {
        const auto& face = faces[static_cast<std::size_t>(id)];
        return {vertices[static_cast<std::size_t>(face[0])],
                vertices[static_cast<std::size_t>(face[1])],
                vertices[static_cast<std::size_t>(face[2])]};
    };

    // Twice the center of each triangle's box: only the order along an axis matters.
    std::vector<Vec3> center(count);
    std::vector<std::int32_t> order(count);
    for (std::size_t i = 0; i < count; ++i) {
        order[i] = static_cast<std::int32_t>(i);
        const auto [a, b, c] = corners(order[i]);
        for (std::size_t axis = 0; axis < 3; ++axis) {
            center[i][axis] = std::min(std::min(a[axis], b[axis]), c[axis]) +
                              std::max(std::max(a[axis], b[axis]), c[axis]);
        }
    }

    // Split the triangles at the median center along the axis on which the centers spread most.
    // The id breaks ties, so the order is strict and equal centers are halved like any others:
    // the depth depends on the count alone, and the list of open ranges replaces recursion.
    struct Range {
        std::size_t node;
        std::size_t begin;
        std::size_t end;
    };
    nodes_.emplace_back();
    std::vector<Range> ranges;
    std::vector<Range> open{{0, 0, count}};
    while (!open.empty()) {
        const Range range = open.back();
        open.pop_back();
        ranges.push_back(range);
        const std::size_t size = range.end - range.begin;
        if (size <= kMaxLeafTriangles) {
            nodes_[range.node].first = static_cast<std::int32_t>(range.begin);
            nodes_[range.node].count = static_cast<std::int32_t>(size);
            continue;
        }
        const auto at = [&](std::size_t i) {
            return order.begin() + static_cast<std::ptrdiff_t>(i);
        };
        Vec3 lo{kInfinity, kInfinity, kInfinity};
        Vec3 hi{-kInfinity, -kInfinity, -kInfinity};
        for (auto it = at(range.begin); it != at(range.end); ++it) {
            const Vec3& c = center[static_cast<std::size_t>(*it)];
            for (std::size_t axis = 0; axis < 3; ++axis) {
                lo[axis] = std::min(lo[axis], c[axis]);
                hi[axis] = std::max(hi[axis], c[axis]);
            }
        }
        const Vec3 spread = difference(hi, lo);
        const auto split_axis = static_cast<std::size_t>(
            std::max_element(spread.begin(), spread.end()) - spread.begin());
        const std::size_t middle = range.begin + size / 2;
        std::nth_element(at(range.begin), at(middle), at(range.end),
                         [&](std::int32_t i, std::int32_t j) {
                             const double x = center[static_cast<std::size_t>(i)][split_axis];
                             const double y = center[static_cast<std::size_t>(j)][split_axis];
                             return x < y || (x == y && i < j);
                         });
        const std::size_t child = nodes_.size();
        nodes_.resize(child + 2);
        nodes_[range.node].first = static_cast<std::int32_t>(child);
        nodes_[range.node].count = 0;
        open.push_back({child + 1, middle, range.end});
        open.push_back({child, range.begin, middle});
    }

    triangles_.reserve(count);
    for (const std::int32_t id : order) {
        triangles_.push_back(prepare_triangle(corners(id), id));
    }

    // Children come after their parent, so going backwards every child box is ready, and so is the
    // sum of the normals below every child, each as long as twice the area of its triangle.
    for (auto node = nodes_.rbegin(); node != nodes_.rend(); ++node) {
        const auto first = static_cast<std::size_t>(node->first);
        const auto merge = [&](const Box& box) {
            for (std::size_t axis = 0; axis < 3; ++axis) {
                node->box.lo[axis] = std::min(node->box.lo[axis], box.lo[axis]);
                node->box.hi[axis] = std::max(node->box.hi[axis], box.hi[axis]);
            }
        };
        if (node->count == 0) {
            node->box = nodes_[first].box;
            merge(nodes_[first + 1].box);
            node->normal = sum(nodes_[first].normal, nodes_[first + 1].normal);
        } else {
            node->box = triangle_box(triangles_[first]);
            for (std::size_t i = 1; i < static_cast<std::size_t>(node->count); ++i) {
                merge(triangle_box(triangles_[first + i]));
            }
            node->normal = {};
            for (std::size_t i = 0; i < static_cast<std::size_t>(node->count); ++i) {
                const auto [a, b, c] = corners(order[first + i]);
                node->normal = sum(node->normal, cross(difference(b, a), difference(c, a)));
            }
        }
    }

    // The slabs. This takes one pass over all triangles for each level of the tree.
    for (const Range& range : ranges) {
        Node& node = nodes_[range.node];
        // The factor below 1 keeps the length at or below 1 after the rounding. Too short a sum has
        // no accurate length, and one that is too long has the inverse 0: the normal is then 0.
        const double factor =
            std::sqrt(inverse_or_zero(dot(node.normal, node.normal))) * (1.0 - 0x1p-48);
        for (double& x : node.normal) {
            x *= factor;
        }
        node.low = kInfinity;
        node.high = -kInfinity;
        for (std::size_t i = range.begin; i < range.end; ++i) {
            for (const Vec3& vertex : triangles_[i].vertex) {
                const double along = dot(node.normal, vertex);
                node.low = std::min(node.low, along);
                node.high = std::max(node.high, along);
            }
        }
    }
}

void TriangleBvh::search_tree(Search& search) const noexcept {
    struct Waiting {
        std::size_t node;
        double distance_sq;
    };
    std::array<Waiting, kMaxDepth> waiting;
    std::size_t waiting_count = 0;
    std::size_t current = 0;
    for (;;) {
        const Node& node = nodes_[current];
        const auto first = static_cast<std::size_t>(node.first);
        if (search.can_skip(node)) {
            // Go on with the nodes that wait.
        } else if (node.count == 0) {
            Waiting nearer{first, box_distance_sq(search.point, nodes_[first].box)};
            Waiting farther{first + 1, box_distance_sq(search.point, nodes_[first + 1].box)};
            if (farther.distance_sq < nearer.distance_sq) {
                std::swap(nearer, farther);
            }
            if (farther.distance_sq <= search.limit_sq) {
                waiting[waiting_count++] = farther;
            }
            if (nearer.distance_sq <= search.limit_sq) {
                current = nearer.node;
                continue;
            }
        } else {
            for (std::size_t i = 0; i < static_cast<std::size_t>(node.count); ++i) {
                search.visit(triangles_[first + i], first + i);
            }
        }
        // The limit may have dropped since a node was put aside.
        while (waiting_count > 0 && waiting[waiting_count - 1].distance_sq > search.limit_sq) {
            --waiting_count;
        }
        if (waiting_count == 0) {
            break;
        }
        current = waiting[--waiting_count].node;
    }
}

void TriangleBvh::nearest_block(const PointView& points, std::size_t begin, std::size_t end,
                                double* distance, std::int32_t* triangle) const noexcept {
    std::size_t start = 0;
    for (std::size_t row = begin; row < end; ++row) {
        const Vec3 point = points[row];
        Search search{point, slab_margin(point, scale_)};
        // Neighboring points usually have the same nearest triangle, so the one of the previous
        // point is a good first bound. It cannot change the result (points 2 and 3 at the top).
        search.visit(triangles_[start], start);
        search_tree(search);
        distance[row] = search.best;
        triangle[row] = search.id;
        start = search.position;
    }
}

void TriangleBvh::nearest(const PointView& points, std::int64_t threads, double* distance,
                          std::int32_t* triangle) const {
    const std::size_t most_workers = checked_threads(threads);
    for (std::size_t row = 0; row < points.count; ++row) {
        check_coordinates(points[row], "points_m", row);
    }

    const std::size_t blocks = (points.count + kBlockPoints - 1) / kBlockPoints;
    for_each_block(blocks, most_workers, [&](std::size_t, std::size_t block) {
        const std::size_t begin = block * kBlockPoints;
        nearest_block(points, begin, std::min(begin + kBlockPoints, points.count), distance,
                      triangle);
    });
}

// Voxels that are close together have nearly the same few triangles near them. So the triangles near
// a tile of voxels are looked up once, and every voxel of the tile goes through that short list.
//
// The list is sorted by a lower bound of the distance from the center c of the tile to each
// triangle, and `beyond` is a lower bound for all triangles that are not in it: the reach of
// the search for them.
//
// Claim: if the lower bound of T at c is above best + r + margin, where r is the distance from the
// voxel center p to c and the margin is slab_margin for the farther of the two, then d(p, T) > best.
//
// Proof. Let e and S be as at slab_margin, and D(x) the exact distance from a point x to T.
// (a) The bound is the computed distance from c to the box of T, or to the slab of its node. Each
//     is at most D(c) + 20 * e * S: for the box by three gaps and their length, for the slab by
//     steps (a) and (b) at slab_margin.
// (b) D(p) >= D(c) - |p - c| by the triangle inequality, and r is off by a few e * S.
// (c) d(p, T) is at least D(p) minus a small multiple of e * S (step (c) at slab_margin).
// The margin is 8192 * e * S, far more than all of these together, as it is there.
// So neither the end of the loop below nor what the list leaves out can lose a nearer triangle or a
// tie. Where the claim does not cover what was left out, the voxel goes through the whole tree.
struct TriangleBvh::Tile {
    struct Near {
        double bound;
        std::size_t position;
    };
    std::vector<Near> near;
    double beyond = 0.0;
    std::vector<std::size_t> open;
    std::size_t start = 0;  // the best triangle of the last voxel
};

// Returns false, without a list, when too many triangles are near.
bool TriangleBvh::collect(const Vec3& center, double reach, Tile& tile) const {
    tile.near.clear();
    tile.beyond = reach;  // what is left out has a larger bound
    tile.open.assign(1, 0);
    while (!tile.open.empty()) {
        const Node& node = nodes_[tile.open.back()];
        tile.open.pop_back();
        const double along = dot(node.normal, center);
        const double slab = std::max(along - node.high, node.low - along);
        if (std::max(slab, std::sqrt(box_distance_sq(center, node.box))) > reach) {
            continue;
        }
        const auto first = static_cast<std::size_t>(node.first);
        if (node.count == 0) {
            tile.open.push_back(first);
            tile.open.push_back(first + 1);
            continue;
        }
        for (std::size_t i = first; i < first + static_cast<std::size_t>(node.count); ++i) {
            const double box = std::sqrt(box_distance_sq(center, triangle_box(triangles_[i])));
            const double bound = std::max(slab, box);
            if (bound <= reach) {
                tile.near.push_back({bound, i});
            }
        }
        if (tile.near.size() > kMostNearTriangles) {
            return false;
        }
    }
    std::sort(tile.near.begin(), tile.near.end(), [](const auto& a, const auto& b) {
        return a.bound < b.bound || (a.bound == b.bound && a.position < b.position);
    });
    return true;
}

// Works on the voxels of one tile through a list of near triangles. Returns false, with nothing
// written, when the tree is the better way.
bool TriangleBvh::nearest_in_tile(const GridView& grid, const Cells& cells, float least_m,
                                  Tile& tile, float* distance, std::int32_t* triangle) const {
    std::size_t inside = 0;
    for (std::size_t i = cells.begin[0]; i < cells.end[0]; ++i) {
        for (std::size_t j = cells.begin[1]; j < cells.end[1]; ++j) {
            const bool* row = grid.mask + (i * grid.shape[1] + j) * grid.shape[2];
            for (std::size_t k = cells.begin[2]; k < cells.end[2]; ++k) {
                inside += row[k] ? 1 : 0;
            }
        }
    }
    if (inside < kFewestVoxels) {
        return inside == 0;
    }
    Vec3 center{};
    Vec3 half{};
    Vec3 largest{};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        const double low = grid.center[axis][cells.begin[axis]];
        const double high = grid.center[axis][cells.end[axis] - 1];
        center[axis] = 0.5 * low + 0.5 * high;
        half[axis] = 0.5 * high - 0.5 * low;
        largest[axis] = std::max(std::abs(low), std::abs(high));
    }
    const double margin = slab_margin(largest, scale_);
    Search middle{center, slab_margin(center, scale_)};
    middle.visit(triangles_[tile.start], tile.start);
    search_tree(middle);
    tile.start = middle.position;
    if (!collect(center, middle.best + 2.0 * std::sqrt(dot(half, half)) + 2.0 * margin, tile)) {
        return false;
    }
    for (std::size_t i = cells.begin[0]; i < cells.end[0]; ++i) {
        for (std::size_t j = cells.begin[1]; j < cells.end[1]; ++j) {
            const std::size_t row = (i * grid.shape[1] + j) * grid.shape[2];
            for (std::size_t k = cells.begin[2]; k < cells.end[2]; ++k) {
                if (!grid.mask[row + k]) {
                    continue;
                }
                const Vec3 point{grid.center[0][i], grid.center[1][j], grid.center[2][k]};
                const Vec3 off = difference(point, center);
                const double slack = std::sqrt(dot(off, off)) + margin;
                Search search{point, slab_margin(point, scale_)};
                search.visit(triangles_[tile.start], tile.start);
                for (const Tile::Near& near : tile.near) {
                    if (near.bound > search.best + slack) {
                        break;
                    }
                    search.visit(triangles_[near.position], near.position);
                }
                if (search.best + slack > tile.beyond) {
                    // Only where squares underflow: the reach has room for every voxel.
                    search_tree(search);
                }
                tile.start = search.position;
                distance[row + k] = std::max(static_cast<float>(search.best), least_m);
                triangle[row + k] = search.id;
            }
        }
    }
    return true;
}

// Works on the voxels of a block one by one, along z, like nearest_block.
void TriangleBvh::nearest_in_rows(const GridView& grid, const Cells& cells, float least_m,
                                  std::size_t start, float* distance,
                                  std::int32_t* triangle) const noexcept {
    for (std::size_t i = cells.begin[0]; i < cells.end[0]; ++i) {
        for (std::size_t j = cells.begin[1]; j < cells.end[1]; ++j) {
            const std::size_t row = (i * grid.shape[1] + j) * grid.shape[2];
            for (std::size_t k = cells.begin[2]; k < cells.end[2]; ++k) {
                if (!grid.mask[row + k]) {
                    continue;
                }
                const Vec3 point{grid.center[0][i], grid.center[1][j], grid.center[2][k]};
                Search search{point, slab_margin(point, scale_)};
                search.visit(triangles_[start], start);
                search_tree(search);
                start = search.position;
                distance[row + k] = std::max(static_cast<float>(search.best), least_m);
                triangle[row + k] = search.id;
            }
        }
    }
}

void TriangleBvh::nearest_in_grid(const GridView& grid, std::int64_t threads, float least_m,
                                  float* distance, std::int32_t* triangle) const {
    const std::size_t most_workers = checked_threads(threads);
    for (std::size_t axis = 0; axis < 3; ++axis) {
        for (std::size_t i = 0; i < grid.shape[axis]; ++i) {
            const double x = grid.center[axis][i];
            if (!(std::abs(x) <= kMaxCoordinate)) {
                throw std::invalid_argument("a voxel center is not finite or above 2^240 m");
            }
            // Equal ones are the rounding of voxels that are small next to their coordinates.
            if (i > 0 && x < grid.center[axis][i - 1]) {
                throw std::invalid_argument("the voxel centers must not decrease along an axis");
            }
        }
    }
    const std::array<std::size_t, 3> size{kTileCells, kTileCells, kRowCells};
    std::array<std::size_t, 3> count{};
    for (std::size_t axis = 0; axis < 3; ++axis) {
        count[axis] = (grid.shape[axis] + size[axis] - 1) / size[axis];
    }
    for_each_block(
        count[0] * count[1] * count[2], most_workers, [&](std::size_t, std::size_t block) {
            const std::array<std::size_t, 3> at{block / count[2] / count[1],
                                                block / count[2] % count[1], block % count[2]};
            Cells cells{};
            for (std::size_t axis = 0; axis < 3; ++axis) {
                cells.begin[axis] = at[axis] * size[axis];
                cells.end[axis] = std::min(cells.begin[axis] + size[axis], grid.shape[axis]);
            }
            const std::size_t stop = cells.end[2];
            Tile tile;
            while (cells.begin[2] < stop) {
                cells.end[2] = std::min(cells.begin[2] + kTileCells, stop);
                if (!nearest_in_tile(grid, cells, least_m, tile, distance, triangle)) {
                    // Most likely the other tiles of the block are like this one.
                    cells.end[2] = stop;
                    nearest_in_rows(grid, cells, least_m, tile.start, distance, triangle);
                }
                cells.begin[2] = cells.end[2];
            }
        });
}

}  // namespace mrfoundry::native
