#pragma once

#include <filesystem>
#include <string>

namespace tachyon {

// For a private, freshly initialized worktree with no index and ordinary
// checkout settings. False means the caller should use Git's checkout logic.
bool checkout(const std::filesystem::path& worktree, const std::string& commit_oid);

} // namespace tachyon
