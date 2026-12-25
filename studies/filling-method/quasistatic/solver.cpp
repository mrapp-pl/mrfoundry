// Quasi-static filling on a voxel grid. Derivations and limits: NOTES.md.
//
// Three independent parts with C interfaces:
//   eikonal_*    distance of every cell from the metal source, through the cavity
//   pools_*      merge tree of basins and the event-driven spreading of volume in it
//   potential_*  pressure-driven front (implicit step with p >= 0 and fill <= 1)
//
// Cells are numbered c = (i * ny + j) * nz + k. All work is serial.

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <queue>
#include <utility>
#include <vector>

namespace {

constexpr double INF = std::numeric_limits<double>::infinity();
enum Kind : uint8_t { OPEN = 0, WALL = 1, SLIP = 2, INLET = 3, PRESSURE_INLET = 4, OUTFLOW = 5 };

struct Grid {
    std::array<int, 3> n{};
    std::array<int, 3> stride{};
    std::array<int, 3> periodic{};
    int cells = 0;

    Grid(const int* shape, const int* wrap)
        : n{shape[0], shape[1], shape[2]},
          stride{shape[1] * shape[2], shape[2], 1},
          periodic{wrap[0], wrap[1], wrap[2]},
          cells(shape[0] * shape[1] * shape[2]) {}

    // Neighbor along an axis, side 0 (lower index) or 1 (higher index); -1 outside the grid.
    int next(int c, int axis, int side) const {
        const int at = (c / stride[axis]) % n[axis];
        if (side == 0) {
            if (at > 0) return c - stride[axis];
            return periodic[axis] ? c + (n[axis] - 1) * stride[axis] : -1;
        }
        if (at < n[axis] - 1) return c + stride[axis];
        return periodic[axis] ? c - (n[axis] - 1) * stride[axis] : -1;
    }
};

// --- pools ------------------------------------------------------------------------------------

using Level = int64_t;  // heights in units of dx / PER_CELL, so that equal heights are equal
constexpr Level PER_CELL = 1 << 20;

struct Event {
    Level level;
    int change;  // +1: a cell starts to fill at this level, -1: it is full
};

struct Node {
    Level low = 0, high = 0;
    int parent = -1;
    bool dead = false;  // connected to a sink: can never fill as a whole
    bool sink = false;  // the sink itself
    bool closed = false;
    std::vector<int> children;
    // Cells of the level `low` that touch a child: where metal leaves or enters it.
    std::vector<std::pair<int, int>> contacts;  // child, cell
    std::vector<Event> events;
    // filling, volumes in units of cells * PER_CELL
    double capacity = INF, volume = 0.0, level = 0.0;
    int active0 = 0, active = 0;
    double volume0 = 0.0;
    size_t cursor = 0;
    bool started = false, full = false;
};

struct Pools {
    Grid grid;
    std::vector<Level> key;    // level at which a cell starts to fill
    std::vector<int> node_of;  // node in which the cell started, -1: not reachable
    std::vector<int> seen;     // number of the last search that came to the cell
    std::vector<Node> nodes;
    double entered = 0.0, left = 0.0, blocked = 0.0;
    int64_t events_done = 0;

    using Shares = std::vector<std::pair<int, double>>;  // leaf, share
    int search = 0;
    int version = 1;  // grows when a pool gets full: older ways of a spill are void
    std::map<int, std::pair<int, Shares>> spills;
    std::vector<int> last_cells;
    std::vector<double> last_shares;
    Shares last_leaves;

    explicit Pools(const Grid& g) : grid(g) {}

    void build(const uint8_t* type, const Level* keys, const double* distance) {
        key.assign(keys, keys + grid.cells);
        node_of.assign(grid.cells, -1);
        seen.assign(grid.cells, 0);
        std::vector<int> order;
        for (int c = 0; c < grid.cells; ++c)
            if ((type[c] == OPEN || type[c] == OUTFLOW) && std::isfinite(distance[c]))
                order.push_back(c);
        std::sort(order.begin(), order.end(),
                  [&](int a, int b) { return key[a] != key[b] ? key[a] < key[b] : a < b; });
        std::vector<int> up(grid.cells), top(grid.cells, -1);  // union-find; node of a root
        std::vector<int> size(grid.cells, 1);
        for (int c = 0; c < grid.cells; ++c) up[c] = c;
        auto find = [&](int c) {
            while (up[c] != c) c = up[c] = up[up[c]];
            return c;
        };
        auto join = [&](int a, int b) {
            a = find(a);
            b = find(b);
            if (a == b) return;
            if (size[a] > size[b]) std::swap(a, b);
            up[a] = b;
            size[b] += size[a];
        };
        struct Touch {
            int root, child, cell;
            auto operator<=>(const Touch&) const = default;
        };
        std::vector<Touch> touch;
        size_t full_next = 0;
        // All cells of one level at once, so that no cell number decides anything.
        for (size_t begin = 0, end = 0; begin <= order.size(); begin = end) {
            const bool last = begin == order.size();
            const Level level = last ? std::numeric_limits<Level>::max() : key[order[begin]];
            for (; full_next < begin && key[order[full_next]] + PER_CELL <= level; ++full_next) {
                const int c = order[full_next];
                if (type[c] != OPEN) continue;
                Node& node = nodes[top[find(c)]];
                if (!node.dead) node.events.push_back({key[c] + PER_CELL, -1});
            }
            if (last) break;
            while (end < order.size() && (end < begin || key[order[end]] == level)) ++end;
            touch.clear();
            for (size_t i = begin; i < end; ++i) {
                const int c = order[i];
                if (type[c] == OUTFLOW) {
                    node_of[c] = add_node(level);
                    nodes[node_of[c]].dead = nodes[node_of[c]].sink = true;
                    touch.push_back({0, node_of[c], c});
                }
                for (const int b : around(c))
                    if (b >= 0 && node_of[b] >= 0 && key[b] < level)
                        touch.push_back({0, top[find(b)], c});
            }
            for (size_t i = begin; i < end; ++i)
                for (const int b : around(order[i]))
                    if (b >= 0 && (node_of[b] >= 0 || (reached(b, type, distance) && key[b] == level)))
                        join(order[i], b);
            for (Touch& t : touch) t.root = find(t.cell);
            std::sort(touch.begin(), touch.end());
            touch.erase(std::unique(touch.begin(), touch.end()), touch.end());
            for (size_t i = begin; i < end; ++i) top[find(order[i])] = -1;
            for (size_t i = 0, j = 0; i < touch.size(); i = j) {
                const int root = touch[i].root;
                bool several = false;
                for (j = i; j < touch.size() && touch[j].root == root; ++j)
                    several |= touch[j].child != touch[i].child;
                top[root] = several ? add_node(level) : touch[i].child;
                if (!several) continue;
                Node& node = nodes[top[root]];
                for (size_t k = i; k < j; ++k) {
                    node.contacts.emplace_back(touch[k].child, touch[k].cell);
                    if (k > i && touch[k].child == touch[k - 1].child) continue;
                    Node& child = nodes[touch[k].child];
                    node.children.push_back(touch[k].child);
                    node.dead |= child.dead;
                    child.parent = top[root];
                    child.high = level;
                    child.closed = true;
                }
            }
            for (size_t i = begin; i < end; ++i) {
                const int c = order[i], root = find(c);
                if (top[root] < 0) top[root] = add_node(level);
                if (type[c] == OUTFLOW) continue;
                node_of[c] = top[root];
                if (!nodes[top[root]].dead) nodes[top[root]].events.push_back({level, +1});
            }
        }
        for (Node& node : nodes) prepare(node);
    }

    static bool reached(int c, const uint8_t* type, const double* distance) {
        return (type[c] == OPEN || type[c] == OUTFLOW) && std::isfinite(distance[c]);
    }

    std::array<int, 6> around(int c) const {
        std::array<int, 6> cells{};
        for (int axis = 0; axis < 3; ++axis)
            for (int side = 0; side < 2; ++side) cells[2 * axis + side] = grid.next(c, axis, side);
        return cells;
    }

    int add_node(Level level) {
        nodes.emplace_back();
        nodes.back().low = level;
        return static_cast<int>(nodes.size()) - 1;
    }

    void prepare(Node& node) {
        if (node.dead) return;
        for (int child : node.children) {
            node.volume0 += nodes[child].capacity;
            node.active0 += nodes[child].active;
        }
        // Run through the events once for the capacity, then rewind.
        double level = static_cast<double>(node.low), volume = node.volume0;
        int active = node.active0;
        for (const Event& e : node.events) {
            volume += active * (static_cast<double>(e.level) - level);
            level = static_cast<double>(e.level);
            active += e.change;
        }
        if (node.closed) volume += active * (static_cast<double>(node.high) - level);
        node.capacity = volume;
        node.active = active;  // read by the parent, which is prepared later
        node.started = node.children.empty();
    }

    void start(Node& node) {
        node.started = true;
        rewind(node);
    }
    void rewind(Node& node) {
        node.volume = node.volume0;
        node.level = static_cast<double>(node.low);
        node.active = node.active0;
        node.cursor = 0;
    }
    void rewind_leaves() {
        for (Node& node : nodes)
            if (node.children.empty() && !node.dead) rewind(node);
    }

    void pour(Node& node, double amount) {
        node.volume += amount;
        while (amount > 0.0) {
            const bool more = node.cursor < node.events.size();
            const double next = more ? static_cast<double>(node.events[node.cursor].level)
                                     : (node.closed ? static_cast<double>(node.high) : INF);
            const double room = node.active > 0 ? node.active * (next - node.level) : 0.0;
            if (node.active > 0 && amount < room) {
                node.level += amount / node.active;
                return;
            }
            if (!more) {
                if (std::isfinite(next)) node.level = next;
                return;  // full up to rounding
            }
            amount -= room;
            node.level = next;
            node.active += node.events[node.cursor++].change;
        }
    }

    // Neighbors into which metal runs down from c: those with the lowest key under that of c.
    int below(int c, std::array<int, 6>& found) const {
        int count = 0;
        for (const int b : around(c)) {
            if (b < 0 || node_of[b] < 0 || key[b] >= key[c]) continue;
            if (count > 0 && key[b] > key[found[0]]) continue;
            if (count > 0 && key[b] < key[found[0]]) count = 0;
            found[count++] = b;
        }
        return count;
    }

    // Leaves that metal reaches which lands on cells with given shares. A shelf (joined cells of
    // one level with no way down) gives its metal over its edge, in equal parts per face.
    Shares leaves(const std::vector<std::pair<int, double>>& start) {
        std::map<std::pair<Level, int>, double, std::greater<>> falling;
        std::map<int, double> result;
        for (const auto& [c, share] : start) falling[{key[c], c}] += share;
        ++search;
        std::array<int, 6> down{};
        std::vector<int> shelf, edge;
        while (!falling.empty()) {
            const int c = falling.begin()->first.second;
            const double share = falling.begin()->second;
            falling.erase(falling.begin());
            if (nodes[node_of[c]].sink) {
                result[node_of[c]] += share;
                continue;
            }
            if (const int count = below(c, down); count > 0) {
                for (int i = 0; i < count; ++i) falling[{key[down[i]], down[i]}] += share / count;
                continue;
            }
            shelf.assign(1, c);
            edge.clear();
            seen[c] = search;
            double sum = share;
            for (size_t i = 0; i < shelf.size(); ++i)
                for (const int b : around(shelf[i])) {
                    if (b < 0 || node_of[b] < 0 || key[b] != key[c] || seen[b] == search) continue;
                    std::array<int, 6> other{};
                    if (nodes[node_of[b]].sink || below(b, other) > 0) {
                        edge.push_back(b);
                        continue;
                    }
                    seen[b] = search;
                    shelf.push_back(b);
                    if (const auto at = falling.find({key[b], b}); at != falling.end()) {
                        sum += at->second;
                        falling.erase(at);
                    }
                }
            if (edge.empty()) result[node_of[c]] += sum;
            for (const int b : edge)
                falling[{key[b], b}] += sum / static_cast<double>(edge.size());
        }
        return {result.begin(), result.end()};
    }

    // Where a stream that arrives in `at` ends up now: pools with their shares.
    void route(int at, double share, std::map<int, double>& pools, double& out, double& stuck) {
        for (;;) {
            if (nodes[at].sink) {
                out += share;
                return;
            }
            if (!nodes[at].full) {
                pools[at] += share;
                return;
            }
            const int parent = nodes[at].parent;
            if (parent < 0) {
                stuck += share;
                return;
            }
            Node& p = nodes[parent];
            bool all = !p.dead;
            for (int child : p.children) all = all && nodes[child].full;
            if (!all) {
                spill(at, parent, share, pools, out, stuck);
                return;
            }
            if (!p.started) {
                start(p);
                p.full = p.capacity <= p.volume;
                ++version;
            }
            at = parent;
        }
    }

    void spill(int at, int parent, double share, std::map<int, double>& pools, double& out,
               double& stuck) {
        auto& [made, ways] = spills[at];
        if (made != version) {
            ways = leaves(over_the_rim(at, parent));
            made = version;
        }
        const Shares now = ways;  // the table can change below
        if (now.empty()) stuck += share;
        for (const auto& [leaf, part] : now) route(leaf, share * part, pools, out, stuck);
    }

    // Cells behind the rim of a full pool, with the share of the overflow that goes there. Metal
    // spreads over the level of the rim, over walls and over full neighbors, up to the first
    // cells that stand over a pool that is not full; every face on the way there counts the same.
    std::vector<std::pair<int, double>> over_the_rim(int at, int parent) {
        const Node& p = nodes[parent];
        auto ready = [&](int child) { return nodes[child].full && !nodes[child].dead; };
        std::map<int, std::vector<int>> open_below;  // cell of the rim: children not full
        std::map<int, std::vector<int>> full_below, cells_of;
        for (const auto& [child, cell] : p.contacts) {
            (ready(child) ? full_below : open_below)[cell].push_back(child);
            if (ready(child)) cells_of[child].push_back(cell);
        }
        std::vector<int> way, target;
        ++search;
        auto enter = [&](int cell) {
            if (open_below.count(cell)) {
                target.push_back(cell);
            } else if (seen[cell] != search) {
                seen[cell] = search;
                way.push_back(cell);
            }
        };
        std::vector<int> wet{at};
        size_t next_wet = 0;
        for (size_t i = 0; next_wet < wet.size() || i < way.size();) {
            if (next_wet < wet.size()) {
                for (const int cell : cells_of[wet[next_wet]]) enter(cell);
                ++next_wet;
                continue;
            }
            const int c = way[i++];
            if (const auto found = full_below.find(c); found != full_below.end())
                for (const int child : found->second)
                    if (std::find(wet.begin(), wet.end(), child) == wet.end()) wet.push_back(child);
            for (const int b : around(c))
                if (b >= 0 && node_of[b] >= 0 && key[b] == p.low) enter(b);
        }
        std::vector<std::pair<int, double>> result;
        for (const int cell : target) {
            const double part = 1.0 / static_cast<double>(target.size());
            if (nodes[node_of[cell]].sink) {
                result.emplace_back(cell, part);
                continue;
            }
            // Down into the pool that is not full, not back into a full one.
            std::vector<int> down;
            for (const int b : around(cell)) {
                if (b < 0 || node_of[b] < 0 || key[b] >= key[cell]) continue;
                int child = node_of[b];
                while (nodes[child].parent != parent) child = nodes[child].parent;
                if (!ready(child)) down.push_back(b);
            }
            for (const int b : down) result.emplace_back(b, part / static_cast<double>(down.size()));
        }
        return result;
    }

    void add(int count, const int* cells, const double* shares, double volume) {
        if (!std::equal(cells, cells + count, last_cells.begin(), last_cells.end()) ||
            !std::equal(shares, shares + count, last_shares.begin(), last_shares.end())) {
            last_cells.assign(cells, cells + count);
            last_shares.assign(shares, shares + count);
            double total = 0.0;
            for (int i = 0; i < count; ++i) total += shares[i];
            std::vector<std::pair<int, double>> start;
            for (int i = 0; i < count; ++i) start.emplace_back(cells[i], shares[i] / total);
            last_leaves = leaves(start);
        }
        double rest = volume;
        while (rest > 0.0) {
            ++events_done;
            std::map<int, double> pools;
            double out = 0.0, stuck = 0.0;
            for (const auto& [at, share] : last_leaves) route(at, share, pools, out, stuck);
            double amount = rest;
            for (const auto& [at, share] : pools)
                amount = std::min(amount, (nodes[at].capacity - nodes[at].volume) / share);
            amount = std::max(amount, 0.0);
            for (const auto& [at, share] : pools) {
                Node& node = nodes[at];
                pour(node, amount * share);
                if (node.capacity - node.volume <= 1e-13 * node.capacity) {
                    node.full = true;
                    ++version;
                }
            }
            entered += amount * (1.0 - stuck);
            left += amount * out;
            blocked += amount * stuck;
            rest -= amount;
        }
    }

    void fill(double* out, double* level_out) {
        std::vector<double> level(nodes.size(), -INF);
        for (int i = static_cast<int>(nodes.size()) - 1; i >= 0; --i) {
            const Node& node = nodes[i];
            if (node.dead) continue;
            if (node.parent >= 0 && !nodes[node.parent].dead && nodes[node.parent].started)
                level[i] = level[node.parent];
            else if (node.started)
                level[i] = node.full && node.closed ? static_cast<double>(node.high) : node.level;
        }
        for (int c = 0; c < grid.cells; ++c) {
            out[c] = 0.0;
            level_out[c] = -INF;
            if (node_of[c] < 0) continue;
            const double at = level[node_of[c]];
            level_out[c] = at / PER_CELL;
            out[c] = std::clamp((at - static_cast<double>(key[c])) / PER_CELL, 0.0, 1.0);
        }
    }

    double level_at(int c) {
        int at = node_of[c];
        if (nodes[at].dead) return -INF;
        while (nodes[at].parent >= 0 && !nodes[nodes[at].parent].dead &&
               nodes[nodes[at].parent].started)
            at = nodes[at].parent;
        return nodes[at].started ? nodes[at].level / PER_CELL : -INF;
    }

    int64_t bytes() const {
        int64_t sum = static_cast<int64_t>(grid.cells) * (sizeof(Level) + 2 * sizeof(int));
        for (const Node& node : nodes)
            sum += sizeof(Node) + node.events.capacity() * sizeof(Event) +
                   node.children.capacity() * sizeof(int) +
                   node.contacts.capacity() * sizeof(std::pair<int, int>);
        return sum;
    }
};

// --- potential --------------------------------------------------------------------------------

struct Potential {
    Grid grid;
    std::vector<uint8_t> type;
    std::vector<double> face[3];  // conductance of the face between c and its upper neighbor
    std::vector<double> flow[3];  // volume flow through that face, positive upward in the index
    std::vector<double> p, f, f0;
    std::vector<double> inflow;  // volume flow from INLET faces into a cell
    std::array<double, 3> weight{};  // rho * g * dx along each axis
    double inlet_pressure = 0.0, cell_volume = 0.0, tolerance = 1e-7;
    double entered = 0.0, left = 0.0;
    int64_t iterations = 0, solves = 0;
    int outer_most = 0;
    // compact system of the full cells
    std::vector<int> list, index;
    std::vector<std::array<int, 3>> low, high;
    std::vector<std::array<double, 3>> t_low, t_high;
    std::vector<double> diag, inverse, x, r, z, d, q;
    std::vector<uint8_t> full;

    explicit Potential(const Grid& g) : grid(g) {}

    double conductance(int c, int axis, int side) const {
        if (side == 1) return face[axis][c];
        const int b = grid.next(c, axis, 0);
        return b < 0 ? 0.0 : face[axis][b];
    }
    // Liquid content that gravity can move out of a cell.
    double content(int c) const {
        if (type[c] == PRESSURE_INLET) return 1.0;
        if (type[c] != OPEN) return 0.0;
        if (full[c]) return 1.0;
        return f[c] < 1e-12 ? 0.0 : std::min(f[c], 1.0);  // no endless tail of tiny numbers
    }
    // Volume flow from c to its upper neighbor b.
    double face_flow(int c, int b, int axis) const {
        const double w = weight[axis];
        return face[axis][c] * (p[c] - p[b] + w * content(w > 0.0 ? c : b));
    }
    double net_inflow(int c) const {
        double sum = inflow[c];
        for (int axis = 0; axis < 3; ++axis) {
            const int a = grid.next(c, axis, 0), b = grid.next(c, axis, 1);
            if (a >= 0 && face[axis][a] > 0.0) sum += face_flow(a, c, axis);
            if (b >= 0 && face[axis][c] > 0.0) sum -= face_flow(c, b, axis);
        }
        return sum;
    }

    // Content of the cells that are not full, along gravity: V (f - f0) / dt = in - K f.
    // Returns the largest change of a content.
    double sweep_partial(double dt) {
        int axis = 0;
        for (int a = 1; a < 3; ++a)
            if (std::abs(weight[a]) > std::abs(weight[axis])) axis = a;
        const bool upward = weight[axis] >= 0.0;  // gravity along + axis: go with the index
        const double storage = cell_volume / dt;
        double change = 0.0;
        for (int m = 0; m < grid.cells; ++m) {
            const int c = upward ? m : grid.cells - 1 - m;
            if (type[c] != OPEN || full[c]) continue;
            const double old = f[c];
            f[c] = 0.0;
            double out = 0.0;
            for (int a = 0; a < 3; ++a)
                if (weight[a] != 0.0) out += conductance(c, a, weight[a] > 0.0) * std::abs(weight[a]);
            f[c] = (storage * f0[c] + net_inflow(c)) / (storage + out);
            change = std::max(change, std::abs(f[c] - old));
        }
        return change;
    }

    void precondition(int m) {
        for (int i = 0; i < m; ++i) {
            double s = r[i];
            for (int a = 0; a < 3; ++a)
                if (low[i][a] >= 0) s += t_low[i][a] * z[low[i][a]];
            z[i] = s * inverse[i];
        }
        for (int i = m - 1; i >= 0; --i) {
            double s = 0.0;
            for (int a = 0; a < 3; ++a)
                if (high[i][a] >= 0) s += t_high[i][a] * z[high[i][a]];
            z[i] += s * inverse[i];
        }
    }

    // One round: nine tenths of the error go, or all that matters. True when all did.
    bool solve(double dt, double share = 0.1) {
        ++solves;
        list.clear();
        for (int c = 0; c < grid.cells; ++c)
            if (type[c] == OPEN && full[c]) {
                index[c] = static_cast<int>(list.size());
                list.push_back(c);
            } else {
                index[c] = -1;
            }
        const int m = static_cast<int>(list.size());
        if (m == 0) return true;
        for (auto* v : {&low, &high}) v->resize(m);
        for (auto* v : {&t_low, &t_high}) v->resize(m);
        for (auto* v : {&diag, &inverse, &x, &r, &z, &d, &q}) v->resize(m);
        for (int i = 0; i < m; ++i) {
            const int c = list[i];
            double sum = 0.0;
            for (int a = 0; a < 3; ++a) {
                low[i][a] = high[i][a] = -1;
                t_low[i][a] = t_high[i][a] = 0.0;
                for (int side = 0; side < 2; ++side) {
                    const int b = grid.next(c, a, side);
                    const double t = conductance(c, a, side);
                    if (b < 0 || t == 0.0) continue;
                    if (b == c) continue;
                    sum += t;
                    if (index[b] < 0) {
                        // A partly filled cell above gives back part of what it gets: with
                        // V (f - f0) / dt = T p - K f its answer to p is T / (V / dt + K).
                        const bool above = (side == 1 ? -1.0 : 1.0) * weight[a] > 0.0;
                        if (above && type[b] == OPEN) {
                            const double k = t * std::abs(weight[a]);
                            sum -= t * k / (cell_volume / dt + k);
                        }
                        continue;
                    }
                    // A periodic neighbor can have the other order.
                    if (index[b] < i && low[i][a] < 0) {
                        low[i][a] = index[b];
                        t_low[i][a] = t;
                    } else if (index[b] > i && high[i][a] < 0) {
                        high[i][a] = index[b];
                        t_high[i][a] = t;
                    } else if (index[b] < i) {
                        t_low[i][a] += t;  // two cells that touch on both sides
                    } else {
                        t_high[i][a] += t;
                    }
                }
            }
            diag[i] = sum * (1.0 + 1e-10);  // keeps a closed full cavity solvable
            x[i] = p[c];
            // Residual: net inflow must equal the growth that is still possible.
            r[i] = net_inflow(c) - cell_volume * (1.0 - f0[c]) / dt - 1e-10 * sum * x[i];
        }
        // Modified incomplete factorization without fill-in (dropped terms go to the diagonal).
        for (int i = 0; i < m; ++i) {
            double e = diag[i];
            for (int a = 0; a < 3; ++a) {
                const int b = low[i][a];
                if (b < 0) continue;
                const double w = t_low[i][a] * inverse[b];
                double others = 0.0;
                for (int o = 0; o < 3; ++o)
                    if (o != a && high[b][o] != i) others += t_high[b][o];
                e -= w * (t_low[i][a] + 0.97 * others);
            }
            inverse[i] = 1.0 / (e > 0.25 * diag[i] ? e : diag[i]);
        }
        const double limit = tolerance * cell_volume / dt;
        double goal = limit;
        bool exact = true;
        double rz = 0.0;
        for (int step = 0; step < 2000; ++step) {
            double worst = 0.0;
            for (int i = 0; i < m; ++i) worst = std::max(worst, std::abs(r[i]));
            if (step == 0) {
                goal = std::max(limit, share * worst);
                exact = goal <= limit;
            }
            if (worst <= goal) break;
            ++iterations;
            precondition(m);
            double now = 0.0;
            for (int i = 0; i < m; ++i) now += r[i] * z[i];
            const double beta = step == 0 ? 0.0 : now / rz;
            rz = now;
            for (int i = 0; i < m; ++i) d[i] = z[i] + beta * d[i] * (step > 0);
            double dq = 0.0;
            for (int i = 0; i < m; ++i) {
                double s = diag[i] * d[i];
                for (int a = 0; a < 3; ++a) {
                    if (low[i][a] >= 0) s -= t_low[i][a] * d[low[i][a]];
                    if (high[i][a] >= 0) s -= t_high[i][a] * d[high[i][a]];
                }
                q[i] = s;
                dq += d[i] * s;
            }
            if (!(dq > 0.0)) break;
            const double alpha = rz / dq;
            for (int i = 0; i < m; ++i) {
                x[i] += alpha * d[i];
                r[i] -= alpha * q[i];
            }
        }
        for (int i = 0; i < m; ++i) p[list[i]] = x[i];
        return exact;
    }

    void step(double dt) {
        f0 = f;
        int outer = 0;
        for (; outer < 60; ++outer) {
            const double moved = sweep_partial(dt);
            const bool exact = solve(dt);
            int changed = 0;
            for (int c = 0; c < grid.cells; ++c) {
                if (type[c] != OPEN) continue;
                if (full[c] && p[c] < 0.0) {
                    full[c] = 0;
                    p[c] = 0.0;
                    ++changed;
                } else if (!full[c]) {
                    const double g = f0[c] + dt / cell_volume * net_inflow(c);
                    if (g > 1.0 + 1e-6) {
                        full[c] = 1;
                        ++changed;
                    }
                }
            }
            if (changed == 0 && exact && moved < 1e-6) break;
        }
        outer_most = std::max(outer_most, outer);
        // Flows once per face, then the same number is added on one side and taken on the other.
        for (int axis = 0; axis < 3; ++axis)
            for (int c = 0; c < grid.cells; ++c) {
                flow[axis][c] = 0.0;
                if (face[axis][c] == 0.0) continue;
                flow[axis][c] = face_flow(c, grid.next(c, axis, 1), axis);
            }
        f = f0;
        for (int c = 0; c < grid.cells; ++c) {
            if (type[c] == OPEN) {
                f[c] += dt / cell_volume * inflow[c];
                entered += dt * inflow[c];
            }
            for (int axis = 0; axis < 3; ++axis) {
                const double v = dt * flow[axis][c];
                if (v == 0.0) continue;
                const int b = grid.next(c, axis, 1);
                move(c, -v);
                move(b, v);
            }
        }
    }
    void move(int c, double v) {
        if (type[c] == OPEN)
            f[c] += v / cell_volume;
        else if (type[c] == OUTFLOW)
            left += v;
        else
            entered -= v;
    }
    int64_t bytes() const {
        return static_cast<int64_t>(grid.cells) * (10 * 8 + 2 + 4) +
               static_cast<int64_t>(list.capacity()) * (4 + 2 * 12 + 2 * 24 + 7 * 8);
    }
};

}  // namespace

extern "C" {

// Distance from the source through the cells with pass != 0. distance holds the start values
// (finite in source cells, infinite elsewhere). order receives the cells by growing distance.
int eikonal(const int* shape, const int* wrap, const uint8_t* pass, double dx, double* distance,
            int* order) {
    const Grid grid(shape, wrap);
    using Entry = std::pair<double, int>;
    std::priority_queue<Entry, std::vector<Entry>, std::greater<>> heap;
    std::vector<uint8_t> done(grid.cells, 0);
    for (int c = 0; c < grid.cells; ++c)
        if (std::isfinite(distance[c])) heap.push({distance[c], c});
    int count = 0;
    while (!heap.empty()) {
        const auto [value, c] = heap.top();
        heap.pop();
        if (done[c]) continue;
        done[c] = 1;
        order[count++] = c;
        if (pass[c] == 2) continue;  // a sink: nothing comes back from it
        for (int axis = 0; axis < 3; ++axis)
            for (int side = 0; side < 2; ++side) {
                const int b = grid.next(c, axis, side);
                if (b < 0 || !pass[b] || done[b]) continue;
                // One-sided differences: sum over axes of ((t - a) / dx)^2 = 1.
                std::array<double, 3> a{INF, INF, INF};
                for (int o = 0; o < 3; ++o)
                    for (int s = 0; s < 2; ++s) {
                        const int e = grid.next(b, o, s);
                        if (e >= 0 && pass[e] == 1 && done[e]) a[o] = std::min(a[o], distance[e]);
                    }
                std::sort(a.begin(), a.end());
                double t = a[0] + dx, sum = a[0], squares = a[0] * a[0];
                for (int m = 1; m < 3 && a[m] < t; ++m) {
                    sum += a[m];
                    squares += a[m] * a[m];
                    const double k = m + 1;
                    const double root = sum * sum - k * (squares - dx * dx);
                    t = (sum + std::sqrt(std::max(root, 0.0))) / k;
                }
                if (t < distance[b]) {
                    distance[b] = t;
                    heap.push({t, b});
                }
            }
    }
    return count;
}

// Volume flows that carry `growth` (m3/s per cell) from the source to the cells, against the
// growing distance. What arrives at a source cell comes from the inlet.
void carry(const int* shape, const int* wrap, int count, const int* order, const double* distance,
           double* growth, double* flow_x, double* flow_y, double* flow_z) {
    const Grid grid(shape, wrap);
    double* flow[3] = {flow_x, flow_y, flow_z};
    for (int m = count - 1; m >= 0; --m) {
        const int c = order[m];
        if (growth[c] == 0.0) continue;
        std::array<double, 6> w{};
        double total = 0.0;
        for (int axis = 0; axis < 3; ++axis)
            for (int side = 0; side < 2; ++side) {
                const int b = grid.next(c, axis, side);
                if (b < 0 || !(distance[b] < distance[c])) continue;
                total += w[2 * axis + side] = distance[c] - distance[b];
            }
        if (total == 0.0) continue;
        for (int axis = 0; axis < 3; ++axis)
            for (int side = 0; side < 2; ++side) {
                if (w[2 * axis + side] == 0.0) continue;
                const int b = grid.next(c, axis, side);
                const double v = growth[c] * w[2 * axis + side] / total;
                growth[b] += v;
                if (side == 0)
                    flow[axis][b] += v;
                else
                    flow[axis][c] -= v;
            }
    }
}

void* pools_new(const int* shape, const int* wrap, const uint8_t* type, const int64_t* key,
                const double* distance) {
    auto* pools = new Pools(Grid(shape, wrap));
    pools->build(type, key, distance);
    pools->rewind_leaves();
    return pools;
}
void pools_free(void* h) { delete static_cast<Pools*>(h); }
int64_t pools_per_cell() { return PER_CELL; }
// volume in cells; totals receives entered, left, blocked (cells)
void pools_add(void* h, int count, const int* cells, const double* shares, double volume,
               double* totals) {
    auto* pools = static_cast<Pools*>(h);
    pools->add(count, cells, shares, volume * PER_CELL);
    totals[0] = pools->entered / PER_CELL;
    totals[1] = pools->left / PER_CELL;
    totals[2] = pools->blocked / PER_CELL;
}
void pools_fill(void* h, double* fill, double* level) { static_cast<Pools*>(h)->fill(fill, level); }
double pools_level(void* h, int cell) { return static_cast<Pools*>(h)->level_at(cell); }
int64_t pools_events(void* h) { return static_cast<Pools*>(h)->events_done; }
int64_t pools_bytes(void* h) { return static_cast<Pools*>(h)->bytes(); }

void* potential_new(const int* shape, const int* wrap, const uint8_t* type, const double* mobility,
                    const double* fill, const double* inflow, double dx, const double* weight,
                    double inlet_pressure, double tolerance) {
    auto* s = new Potential(Grid(shape, wrap));
    const int n = s->grid.cells;
    s->type.assign(type, type + n);
    s->f.assign(fill, fill + n);
    s->f0 = s->f;
    s->inflow.assign(inflow, inflow + n);
    s->p.assign(n, 0.0);
    s->index.assign(n, -1);
    s->full.assign(n, 0);
    s->weight = {weight[0], weight[1], weight[2]};
    s->cell_volume = dx * dx * dx;
    s->tolerance = tolerance;
    auto wet = [&](int c) {
        return type[c] == OPEN || type[c] == PRESSURE_INLET || type[c] == OUTFLOW;
    };
    for (int c = 0; c < n; ++c) {
        if (type[c] == PRESSURE_INLET) s->p[c] = inlet_pressure;
        if (type[c] == OPEN && fill[c] >= 1.0) s->full[c] = 1;
    }
    for (int axis = 0; axis < 3; ++axis) {
        s->face[axis].assign(n, 0.0);
        s->flow[axis].assign(n, 0.0);
        for (int c = 0; c < n; ++c) {
            const int b = s->grid.next(c, axis, 1);
            if (b < 0 || !wet(c) || !wet(b) || (type[c] != OPEN && type[b] != OPEN)) continue;
            // Two half cells in series; a boundary cell takes the value of the open cell.
            const double mc = type[c] == OPEN ? mobility[c] : mobility[b];
            const double mb = type[b] == OPEN ? mobility[b] : mobility[c];
            s->face[axis][c] = dx * 2.0 * mc * mb / (mc + mb);
        }
    }
    return s;
}
// Volume flows of least loss in cells of type OPEN with given sources (their sum is zero in every
// connected part). pressure: start value and result. Returns the number of CG iterations.
int64_t least_loss_flow(void* h, double* pressure, double* flow_x, double* flow_y,
                        double* flow_z) {
    auto* s = static_cast<Potential*>(h);
    std::copy(pressure, pressure + s->grid.cells, s->p.begin());
    s->solve(1.0, 0.0);
    std::copy(s->p.begin(), s->p.end(), pressure);
    double* flow[3] = {flow_x, flow_y, flow_z};
    for (int axis = 0; axis < 3; ++axis)
        for (int c = 0; c < s->grid.cells; ++c)
            flow[axis][c] =
                s->face[axis][c] == 0.0 ? 0.0 : s->face_flow(c, s->grid.next(c, axis, 1), axis);
    return s->iterations;
}
void potential_free(void* h) { delete static_cast<Potential*>(h); }
void potential_stop_inlet(void* h) {
    auto* s = static_cast<Potential*>(h);
    std::fill(s->inflow.begin(), s->inflow.end(), 0.0);
}
void potential_step(void* h, double dt) { static_cast<Potential*>(h)->step(dt); }
// totals: entered m3, left m3, CG iterations, solves, largest number of set changes, bytes
void potential_state(void* h, double* fill, double* pressure, double* flow_x, double* flow_y,
                     double* flow_z, double* totals) {
    const auto* s = static_cast<Potential*>(h);
    std::copy(s->f.begin(), s->f.end(), fill);
    std::copy(s->p.begin(), s->p.end(), pressure);
    double* flow[3] = {flow_x, flow_y, flow_z};
    for (int a = 0; a < 3; ++a) std::copy(s->flow[a].begin(), s->flow[a].end(), flow[a]);
    totals[0] = s->entered;
    totals[1] = s->left;
    totals[2] = static_cast<double>(s->iterations);
    totals[3] = static_cast<double>(s->solves);
    totals[4] = s->outer_most;
    totals[5] = static_cast<double>(s->bytes());
}

}  // extern "C"
