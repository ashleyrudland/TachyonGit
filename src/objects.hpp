#pragma once

#include <filesystem>
#include <optional>
#include <string>
#include <vector>

namespace tachyon {

struct Decoded {
    std::string type;
    std::string data;
};

// Read and verify SHA-1 objects by full lowercase hex ID. Batch results follow
// input order and reuse pack mappings. Throws on absent or unsupported data.
Decoded read_object(const std::filesystem::path& git_dir, const std::string& oid);
std::vector<Decoded> read_objects(const std::filesystem::path& git_dir,
                                  const std::vector<std::string>& oids);

// No output is written on a miss. The caller can exec Git with the original argv.
std::optional<int> try_read_command(const std::vector<std::string>& args);

} // namespace tachyon
