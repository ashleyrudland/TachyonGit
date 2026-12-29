#pragma once

#include <map>
#include <functional>
#include <string>
#include <vector>

namespace tachyon {

struct Remote {
    std::string branch; // Fully qualified default branch, e.g. refs/heads/main.
    std::string head;
    std::map<std::string, std::string> refs; // Branches and unpeeled tags.
    std::map<std::string, std::string> peeled; // tag name -> target object
    bool operator==(const Remote&) const = default;
};

// Public GitHub HTTPS, SHA-1 repositories only. Unsupported responses and I/O
// failures throw std::runtime_error so the caller can fall back to Git.
// head_only omits other branches but keeps tags for shallow clones.
Remote advertise(const std::string& url, bool head_only = false, bool tags = true);

// Writes a pack to output_fd without closing it. Returns the shallow boundaries.
// If a partial clone filter is supplied, fetch the missing objects before
// publishing refs. Verify all packs and their indexes in both modes.
std::vector<std::string> fetch_pack(const std::string& url, const Remote& remote,
                                    bool depth_one, int output_fd, const std::string& filter = {},
                                    bool single = false, bool tags = true);

// Independent stateless requests can run concurrently, each with its own fd.
void fetch_objects(const std::string& url, const std::vector<std::string>& wants, int output_fd,
                   const std::vector<std::string>& haves = {}, bool thin = false,
                   const std::function<void(size_t)>& progress = {});

} // namespace tachyon
