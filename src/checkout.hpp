#pragma once

#include <filesystem>
#include <functional>
#include <memory>
#include <string>
#include <vector>
#include "fast_index.hpp"

namespace tachyon {

// For a private, freshly initialized worktree with no index and ordinary
// checkout settings. False means the caller should use Git's checkout logic.
bool checkout(const std::filesystem::path& worktree, const std::string& commit_oid);

// A fresh, private staging directory is required. Destroying an unfinished
// writer rolls back its entries. Only finish after every pack has succeeded.
struct CheckoutWriter : BlobSink {
    using Git = std::function<std::string(std::vector<std::string>)>;
    virtual ~CheckoutWriter() = default;
    virtual void cancel() noexcept = 0;
    virtual bool finish(const Git& git) = 0;
};

std::unique_ptr<CheckoutWriter> plan_checkout(const std::filesystem::path& worktree,
    const std::string& commit_oid, std::vector<std::string>& wants);

} // namespace tachyon
