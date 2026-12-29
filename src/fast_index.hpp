#pragma once

#include <filesystem>
#include <memory>
#include <string_view>

namespace tachyon {

// Indexing workers may call accept concurrently. Both views expire on
// return. The ID is 20 raw bytes. Keep writes private until the entire
// pack succeeds, since later entries or the trailer can still fail.
struct BlobSink {
    virtual void accept(std::string_view oid, std::string_view body) noexcept = 0;
protected:
    ~BlobSink() = default;
};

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
    friend bool index_pack(const std::filesystem::path&, const std::filesystem::path&, PackGraph*, BlobSink*);
};

// Index a complete immutable SHA-1 pack. A false result means the caller
// should try git index-pack. Never overwrite a pre-existing destination.
bool index_pack(const std::filesystem::path& pack, const std::filesystem::path& idx,
                PackGraph* graph = nullptr, BlobSink* sink = nullptr);

} // namespace tachyon
