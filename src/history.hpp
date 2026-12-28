#pragma once
#include "transport.hpp"
#include <cstddef>
#include <vector>

namespace tachyon {
struct Batch {
    std::vector<std::string> wants;
    std::vector<std::string> haves;
};

// Oldest to newest. Every exclusion has its own positive request in an
// earlier range. Empty means to use a single ordinary upload-pack response.
std::vector<Batch> history(const Remote& remote, size_t ranges);
}
