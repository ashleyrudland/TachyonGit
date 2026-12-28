#pragma once

#include <filesystem>
#include <memory>

namespace tachyon {

// Optional full-clone connectivity check, shared by all concurrent indexers.
// After the last worker joins, a false result requests Git's usual traversal.
class PackGraph {
public:
    PackGraph() noexcept;
    ~PackGraph();
    PackGraph(const PackGraph&) = delete;
    PackGraph& operator=(const PackGraph&) = delete;
    void invalidate() noexcept;
    [[nodiscard]] bool complete() const noexcept;

private:
    struct State;
    std::unique_ptr<State> state_;
    friend bool index_pack(const std::filesystem::path&, const std::filesystem::path&, PackGraph*);
};

// Index a complete immutable SHA-1 pack. A false result means the caller
// should try git index-pack. Never overwrite a pre-existing destination.
bool index_pack(const std::filesystem::path& pack, const std::filesystem::path& idx,
                PackGraph* graph = nullptr);

} // namespace tachyon
