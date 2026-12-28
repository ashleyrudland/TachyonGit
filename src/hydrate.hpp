#pragma once
namespace tachyon {
// Use a lock scoped to this single repository. Foreground requests wait for
// a running worker, background requests return once that worker has started.
int hydrate(const char* git, const char* worktree, bool background, const char* client);
}
