// Runs a fixed list of blocks on several threads.
//
// Who does which block depends on the timing, so a caller whose result must not depend on the
// number of threads makes each block write only its own output.

#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <stdexcept>
#include <string>
#include <system_error>
#include <thread>
#include <vector>

namespace mrfoundry::native {

// Upper limit of a `threads` argument: a guard against a mistyped count.
inline constexpr std::int64_t kMaxThreads = 1024;

// `threads` as a count; std::invalid_argument outside 1..kMaxThreads.
inline std::size_t checked_threads(std::int64_t threads) {
    if (threads < 1 || threads > kMaxThreads) {
        throw std::invalid_argument("threads must be from 1 to " + std::to_string(kMaxThreads) +
                                    ", got " + std::to_string(threads));
    }
    return static_cast<std::size_t>(threads);
}

// Joins the threads when it goes out of scope, also when an exception passes through.
struct ThreadGroup {
    std::vector<std::thread> threads;

    explicit ThreadGroup(std::size_t capacity) { threads.reserve(capacity); }
    ThreadGroup(const ThreadGroup&) = delete;
    ThreadGroup& operator=(const ThreadGroup&) = delete;
    ~ThreadGroup() { join(); }

    void join() noexcept {
        for (std::thread& thread : threads) {
            if (thread.joinable()) {
                thread.join();
            }
        }
    }
};

// Calls work(worker, block) once for every block below `blocks`, on at most `workers` threads,
// this one included. An exception of `work` ends the loop and is thrown here, after all threads
// have ended.
template <typename Work>
void for_each_block(std::size_t blocks, std::size_t workers, const Work& work) {
    workers = std::min(workers, blocks);
    if (workers == 0) {
        return;
    }
    std::atomic<std::size_t> next_block{0};
    std::vector<std::exception_ptr> errors(workers);
    // Exceptions must not leave a thread: that would end the process.
    const auto run = [&](std::size_t worker) noexcept {
        try {
            for (;;) {
                const std::size_t block = next_block.fetch_add(1, std::memory_order_relaxed);
                if (block >= blocks) {
                    return;
                }
                work(worker, block);
            }
        } catch (...) {
            errors[worker] = std::current_exception();
            next_block.store(blocks, std::memory_order_relaxed);
        }
    };
    ThreadGroup group(workers - 1);
    try {
        for (std::size_t worker = 1; worker < workers; ++worker) {
            group.threads.emplace_back(run, worker);
        }
    } catch (const std::system_error&) {
        // The system gives no more threads. The ones that run, and this one, do all the blocks.
    }
    run(0);
    group.join();
    for (const std::exception_ptr& error : errors) {
        if (error) {
            std::rethrow_exception(error);
        }
    }
}

}  // namespace mrfoundry::native
