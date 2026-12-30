// See spheres.hpp.
//
// A voxel x lies in one of the spheres with the centers c and the radii R exactly when the minimum
// of |x - c|^2 - R^2 over all of them is not positive. The minimum is taken along one axis after
// the other. Along a line it is the lower envelope of parabolas of equal width, which is found in
// one pass over the line (Felzenszwalb and Huttenlocher, "Distance Transforms of Sampled
// Functions", Theory of Computing 8, 2012). A value above the limit is dropped after every axis:
// the next ones only add to it.

#include "spheres.hpp"

#include <algorithm>
#include <limits>
#include <memory>
#include <stdexcept>

#include "parallel_blocks.hpp"

namespace mrfoundry::native {

namespace {

constexpr double kNone = std::numeric_limits<double>::infinity();
// Lines along x that are copied together, so that neighbors in memory are read together. A choice
// for speed: it does not change a result.
constexpr std::size_t kLines = 16;

// The minimum along one line.
class Envelope {
public:
    explicit Envelope(std::size_t length) : at_(length), height_(length), from_(length) {}

    // Replaces the values f of the line by min over q of f[q] + step_squared (p - q)^2, or by
    // kNone where that is above `limit`. False when all of them are kNone.
    bool lower(double* f, std::size_t length, double step_squared, double limit) {
        std::size_t count = 0;
        for (std::size_t q = 0; q < length; ++q) {
            if (f[q] == kNone) {
                continue;
            }
            const double place = static_cast<double>(q);
            double start = -kNone;
            while (count > 0) {
                // Where the new parabola comes below the last one.
                const double last = at_[count - 1];
                start = ((f[q] - height_[count - 1]) / (step_squared * (place - last)) + place +
                         last) /
                        2.0;
                if (start > from_[count - 1]) {
                    break;
                }
                --count;
                start = -kNone;
            }
            at_[count] = place;
            height_[count] = f[q];
            from_[count] = start;
            ++count;
        }
        if (count == 0) {
            return false;
        }
        bool any = false;
        std::size_t i = 0;
        for (std::size_t p = 0; p < length; ++p) {
            const double place = static_cast<double>(p);
            while (i + 1 < count && from_[i + 1] <= place) {
                ++i;
            }
            const double away = place - at_[i];
            const double value = height_[i] + step_squared * away * away;
            f[p] = value <= limit ? value : kNone;
            any = any || value <= limit;
        }
        return any;
    }

private:
    std::vector<double> at_;
    std::vector<double> height_;
    std::vector<double> from_;
};

struct Lines {
    explicit Lines(const GridShape& shape)
        : envelope(std::max({shape.x, shape.y, shape.z})),
          buffer(kLines * std::max(shape.x, shape.y)) {}

    Envelope envelope;
    std::vector<double> buffer;
};

// The minimum along up to kLines neighboring lines with the given stride.
void lower_lines(Lines& lines, double* first, std::size_t count, std::size_t length,
                 std::size_t stride, double step_squared, double limit) {
    double* buffer = lines.buffer.data();
    bool used = false;
    for (std::size_t p = 0; p < length; ++p) {
        for (std::size_t line = 0; line < count; ++line) {
            const double value = first[p * stride + line];
            buffer[line * length + p] = value;
            used = used || value != kNone;
        }
    }
    if (!used) {
        return;
    }
    for (std::size_t line = 0; line < count; ++line) {
        lines.envelope.lower(buffer + line * length, length, step_squared, limit);
    }
    for (std::size_t p = 0; p < length; ++p) {
        for (std::size_t line = 0; line < count; ++line) {
            first[p * stride + line] = buffer[line * length + p];
        }
    }
}

}  // namespace

void cover_with_spheres(const GridShape& shape, const std::uint8_t* level,
                        const std::vector<double>& radii, const std::array<double, 3>& spacing,
                        double doubt, std::size_t threads, std::uint8_t* covered) {
    const std::size_t cells = shape.cells();
    if (cells == 0) {
        return;
    }
    std::vector<double> start(radii.size() + 1, kNone);
    double largest = 0.0;
    for (std::size_t i = 0; i < radii.size(); ++i) {
        start[i + 1] = -radii[i] * radii[i];
        largest = std::max(largest, radii[i] * radii[i]);
    }
    const double limit = doubt * largest;
    const std::array<double, 3> squared{spacing[0] * spacing[0], spacing[1] * spacing[1],
                                        spacing[2] * spacing[2]};
    const std::unique_ptr<double[]> values(new double[cells]);
    std::vector<Lines> lines(std::min(threads, std::max(shape.x, shape.y)), Lines(shape));
    // Along z and y, one plane at a time.
    for_each_block(shape.x, lines.size(), [&](std::size_t worker, std::size_t x) {
        double* plane = values.get() + x * shape.plane();
        const std::uint8_t* from = level + x * shape.plane();
        bool used = false;
        for (std::size_t y = 0; y < shape.y; ++y) {
            double* row = plane + y * shape.z;
            bool centers = false;
            for (std::size_t z = 0; z < shape.z; ++z) {
                const std::uint8_t here = from[y * shape.z + z];
                row[z] = start[here];
                centers = centers || here != 0;
            }
            if (centers) {
                lines[worker].envelope.lower(row, shape.z, squared[2], limit);
                used = true;
            }
        }
        if (!used) {
            return;
        }
        for (std::size_t z = 0; z < shape.z; z += kLines) {
            lower_lines(lines[worker], plane + z, std::min(kLines, shape.z - z), shape.y, shape.z,
                        squared[1], limit);
        }
    });
    // Along x.
    for_each_block(shape.y, lines.size(), [&](std::size_t worker, std::size_t y) {
        double* first = values.get() + y * shape.z;
        for (std::size_t z = 0; z < shape.z; z += kLines) {
            const std::size_t count = std::min(kLines, shape.z - z);
            lower_lines(lines[worker], first + z, count, shape.x, shape.plane(), squared[0], limit);
        }
        for (std::size_t x = 0; x < shape.x; ++x) {
            const std::size_t row = x * shape.plane() + y * shape.z;
            for (std::size_t z = 0; z < shape.z; ++z) {
                const double value = values[row + z];
                covered[row + z] = value < -limit   ? kCovered
                                   : value <= limit ? kInDoubt
                                                    : kOutside;
            }
        }
    });
}

void climb_to_covered(const GridShape& shape, const double* values, const unsigned char* inside,
                      const std::uint8_t* codes, const std::array<double, kNeighbors>& distances,
                      double least_slope, std::uint8_t* covered) {
    if (!(least_slope > 0.0) || !std::all_of(distances.begin(), distances.end(),
                                             [](double distance) { return distance > 0.0; })) {
        throw std::invalid_argument("least_slope and distances_m must be positive");
    }
    // The ascent leads to neighbors before and behind, so every voxel needs its code by its cell.
    const std::size_t cells = shape.cells();
    constexpr std::uint8_t kDone = 254;
    const std::unique_ptr<std::uint8_t[]> code(new std::uint8_t[cells]);
    std::size_t next = 0;
    for (std::size_t cell = 0; cell < cells; ++cell) {
        code[cell] = inside[cell] != 0 ? codes[next++] : kDone;
        if (inside[cell] != 0 && code[cell] != kFlat && code[cell] >= kNeighbors) {
            throw std::invalid_argument("codes must be from 0 to 25, or 255");
        }
    }
    std::array<std::array<std::ptrdiff_t, 3>, kNeighbors> offsets{};
    for (std::size_t k = 0; k < kNeighbors; ++k) {
        const std::size_t n = k < kNeighbors / 2 ? k : k + 1;  // without (0, 0, 0)
        offsets[k] = {static_cast<std::ptrdiff_t>(n / 9) - 1,
                      static_cast<std::ptrdiff_t>(n / 3 % 3) - 1,
                      static_cast<std::ptrdiff_t>(n % 3) - 1};
    }
    std::vector<std::size_t> way;
    for (std::size_t first = 0; first < cells; ++first) {
        if (code[first] == kDone) {
            continue;
        }
        std::size_t cell = first;
        way.clear();
        // The values rise along the way, so it does not come back to itself.
        while (code[cell] != kDone && code[cell] != kFlat && covered[cell] != kCovered) {
            const std::uint8_t k = code[cell];
            const auto x = static_cast<std::ptrdiff_t>(cell / shape.plane()) + offsets[k][0];
            const auto y = static_cast<std::ptrdiff_t>(cell / shape.z % shape.y) + offsets[k][1];
            const auto z = static_cast<std::ptrdiff_t>(cell % shape.z) + offsets[k][2];
            if (x < 0 || y < 0 || z < 0 || x >= static_cast<std::ptrdiff_t>(shape.x) ||
                y >= static_cast<std::ptrdiff_t>(shape.y) ||
                z >= static_cast<std::ptrdiff_t>(shape.z)) {
                throw std::invalid_argument("codes must not lead out of the grid");
            }
            const std::size_t target =
                (static_cast<std::size_t>(x) * shape.y + static_cast<std::size_t>(y)) * shape.z +
                static_cast<std::size_t>(z);
            if (inside[target] == 0) {
                throw std::invalid_argument("codes must not lead out of the mask");
            }
            if (!((values[target] - values[cell]) / distances[k] >= least_slope)) {
                break;
            }
            way.push_back(cell);
            cell = target;
        }
        code[cell] = kDone;
        std::uint8_t found = covered[cell];
        while (!way.empty()) {
            const std::size_t back = way.back();
            way.pop_back();
            found = std::max(found, covered[back]);
            covered[back] = found;
            code[back] = kDone;
        }
    }
}

}  // namespace mrfoundry::native
