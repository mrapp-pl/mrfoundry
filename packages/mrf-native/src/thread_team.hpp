// Threads that stay ready between many short loops.
//
// for_each_block in parallel_blocks.hpp starts new threads for every loop. A step of the filling
// solver has hundreds of loops, many shorter than the start of a thread.

#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <system_error>
#include <utility>
#include <vector>

#include "parallel_blocks.hpp"

namespace mrfoundry::native {

class ThreadTeam {
public:
    // `threads` counts the calling thread too.
    explicit ThreadTeam(std::size_t threads)
        : errors_(threads), group_(threads == 0 ? 0 : threads - 1) {
        try {
            for (std::size_t worker = 1; worker < threads; ++worker) {
                group_.threads.emplace_back([this, worker] { serve(worker); });
            }
        } catch (const std::system_error&) {
            // The system gives no more threads: the ones that run do all the blocks.
        }
    }
    ThreadTeam(const ThreadTeam&) = delete;
    ThreadTeam& operator=(const ThreadTeam&) = delete;
    ~ThreadTeam() {
        stop_ = true;
        round_.fetch_add(1, std::memory_order_release);
        round_.notify_all();
        group_.join();
    }

    // Calls work(block) once for every block below `blocks`. Who does which block depends on the
    // timing. An exception of `work` is thrown here after all threads are done with the loop.
    template <typename Work>
    void run(std::size_t blocks, const Work& work) {
        if (blocks <= 1 || group_.threads.empty()) {
            for (std::size_t block = 0; block < blocks; ++block) {
                work(block);
            }
            return;
        }
        call_ = [](const void* context, std::size_t block) {
            (*static_cast<const Work*>(context))(block);
        };
        context_ = &work;
        blocks_ = blocks;
        next_.store(0, std::memory_order_relaxed);
        busy_.store(group_.threads.size(), std::memory_order_relaxed);
        round_.fetch_add(1, std::memory_order_release);
        round_.notify_all();
        take_blocks(0);
        for (;;) {
            const std::size_t busy = wait_for_change(busy_, [](std::size_t n) { return n != 0; });
            if (busy == 0) {
                break;
            }
        }
        for (std::exception_ptr& error : errors_) {
            if (error) {
                const std::exception_ptr first = std::exchange(error, nullptr);
                std::fill(errors_.begin(), errors_.end(), nullptr);
                std::rethrow_exception(first);
            }
        }
    }

private:
    // Looks for a while before it sleeps: the next loop usually comes within microseconds.
    static constexpr int kLooks = 4000;

    template <typename T, typename Unchanged>
    static T wait_for_change(const std::atomic<T>& value, const Unchanged& unchanged) {
        T now = value.load(std::memory_order_acquire);
        for (int look = 0; look < kLooks && unchanged(now); ++look) {
            now = value.load(std::memory_order_acquire);
        }
        if (unchanged(now)) {
            value.wait(now, std::memory_order_acquire);
            now = value.load(std::memory_order_acquire);
        }
        return now;
    }

    void serve(std::size_t worker) noexcept {
        std::uint64_t seen = 0;
        for (;;) {
            std::uint64_t now = seen;
            while (now == seen) {
                now = wait_for_change(round_, [seen](std::uint64_t n) { return n == seen; });
            }
            seen = now;
            if (stop_) {
                return;
            }
            take_blocks(worker);
            if (busy_.fetch_sub(1, std::memory_order_acq_rel) == 1) {
                busy_.notify_all();
            }
        }
    }

    void take_blocks(std::size_t worker) noexcept {
        try {
            for (;;) {
                const std::size_t block = next_.fetch_add(1, std::memory_order_relaxed);
                if (block >= blocks_) {
                    return;
                }
                call_(context_, block);
            }
        } catch (...) {
            errors_[worker] = std::current_exception();
            next_.store(blocks_, std::memory_order_relaxed);
        }
    }

    void (*call_)(const void*, std::size_t) = nullptr;
    const void* context_ = nullptr;
    std::size_t blocks_ = 0;
    std::vector<std::exception_ptr> errors_;
    std::atomic<std::size_t> next_{0};
    std::atomic<std::size_t> busy_{0};
    std::atomic<std::uint64_t> round_{0};
    std::atomic<bool> stop_{false};
    ThreadGroup group_;  // last: its threads use the members above
};

// Cuts `count` items into blocks of a fixed size, so that sums over blocks do not depend on the
// number of threads. Calls work(block, begin, end).
inline constexpr std::size_t kBlockItems = 4096;

inline std::size_t block_count(std::size_t count) { return (count + kBlockItems - 1) / kBlockItems; }

template <typename Work>
void for_items(ThreadTeam& team, std::size_t count, const Work& work) {
    team.run(block_count(count), [&](std::size_t block) {
        const std::size_t begin = block * kBlockItems;
        work(block, begin, std::min(count, begin + kBlockItems));
    });
}

}  // namespace mrfoundry::native
