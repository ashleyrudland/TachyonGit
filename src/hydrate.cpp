#include "hydrate.hpp"
#include <array>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <string_view>
#include <filesystem>
#include <fstream>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

namespace tachyon {
namespace {
constexpr char marker[] = ".git/tachyon-history";
constexpr char log_name[] = ".git/tachyon-history.log";
struct Descriptor {
    int value;
    ~Descriptor() { if (value >= 0) close(value); }
};

bool success(pid_t child) {
    if (child < 1) return false;
    int status = 0;
    pid_t rc;
    do { rc = waitpid(child, &status, 0); } while (rc == -1 && errno == EINTR);
    return rc == child && WIFEXITED(status) && !WEXITSTATUS(status);
}

// The original URL line is immutable. A trailing '+' means that Git was
// asked to update refs and we have not observed a successful transaction.
struct History {
    std::string url_line;
    bool fetching = false;
};

bool read_history(int fd, History& state) {
    std::array<char, 2049> saved{};
    auto n = pread(fd, saved.data(), saved.size(), 0);
    if (n <= 0 || size_t(n) == saved.size()) return false;
    std::string_view url(saved.data(), n);
    state.fetching = url.ends_with("\n+");
    if (state.fetching) url.remove_suffix(1);
    if (!url.starts_with("https://github.com/") || url.find('\n') != url.size()-1 ||
        url.size() >= 2048) return false;
    state.url_line = url;
    return true;
}

// Read from the local config only. Never interpret marker data as a command
// or a remote URL. If the user changes origin, leave that choice to them.
bool same_origin(const char* git, int fd) {
    History saved;
    if (!read_history(fd, saved)) return false;
    std::array<char, 2048> current{};
    int p[2];
    if (pipe(p)) return false;
    auto child = fork();
    if (child == 0) {
        close(p[0]);
        if (dup2(p[1], STDOUT_FILENO) < 0) _exit(127);
        close(p[1]);
        execl(git, git, "config", "--local", "--get-all", "remote.origin.url", nullptr);
        _exit(127);
    }
    close(p[1]);
    size_t used = 0;
    while (used < current.size()) {
        auto count = read(p[0], current.data()+used, current.size()-used);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) break;
        used += size_t(count);
    }
    close(p[0]);
    return success(child) && std::string_view(current.data(), used) == saved.url_line;
}

bool still_owner(int fd) {
    struct stat held{}, name{};
    return !fstat(fd, &held) && !lstat(marker, &name) && S_ISREG(name.st_mode) &&
           held.st_ino == name.st_ino && held.st_dev == name.st_dev && held.st_nlink == 1;
}

// A commit can return while Git's detached maintenance is still repacking.
// Repack rewrites .git/shallow even for an unchanged boundary, invalidating
// fetch's stat check. Let active maintenance finish before Git reads it.
// Never remove a Git lock or block forever on one left by a crashed worker.
void wait_for_maintenance() {
    struct stat st{};
    for (int i = 0; i < 100 && !lstat(".git/objects/maintenance.lock", &st); ++i)
        usleep(20000);
}

// This experiment fetches a complete verified graph concurrently from the
// original GitHub URL. The staging repository exists only for this invocation.
// Publish its immutable packs first, then let Git import refs atomically from
// that repository. Never replace the user's HEAD, local branches or index.
bool import_history(const char* git, int fd, const char* client) {
    namespace fs = std::filesystem;
    char tmp[] = ".git/tachyon-import-XXXXXX";
    if (!mkdtemp(tmp)) return false;
    struct Cleanup {
        const char* path;
        ~Cleanup() { std::error_code ec; std::filesystem::remove_all(path, ec); }
    } cleanup{tmp};
    fs::path stage = fs::path(tmp) / "remote";
    fs::path db = stage / ".git";
    std::string url;
    if (!std::getline(std::ifstream(marker), url) || !url.starts_with("https://github.com/")) return false;
    auto ceiling = fs::absolute(tmp);
    auto pid = fork();
    if (!pid) {
        unsetenv("GIT_DIR");
        unsetenv("GIT_WORK_TREE");
        unsetenv("TACHYON_WORKTREE_FIRST");
        // Start outside the original repository's configuration scope.
        if (chdir(tmp)) _exit(127);
        if (setenv("GIT_CEILING_DIRECTORIES", ceiling.c_str(), 1)) _exit(127);
        execl(client, client, "clone", "--quiet", "--no-checkout", url.c_str(), "remote", nullptr);
        _exit(127);
    }
    if (!success(pid) || !still_owner(fd) || !same_origin(git, fd) || fs::exists(db / "shallow"))
        return false;
    // Require an unchanged default tip. If it advanced, the original tip
    // may have been force-pushed away. A normal unshallow must handle that.
    std::string ref, tip, boundary;
    if (!std::getline(std::ifstream(db / "HEAD"), ref) || !ref.starts_with("ref: refs/heads/") ||
        ref.find("..") != ref.npos || !std::getline(std::ifstream(db / ref.substr(5)), tip) ||
        tip.size() != 40 || tip.find_first_not_of("0123456789abcdef") != tip.npos) return false;
    auto valid_boundary = [&]() {
        std::ifstream f(".git/shallow");
        return std::getline(f, boundary) && boundary == tip && f.peek() == EOF;
    };
    if (!valid_boundary()) return false;
    fs::path packs = db / "objects/pack";
    size_t count = 0;
    for (const auto& item : fs::directory_iterator(packs)) {
        if (item.path().extension() == ".promisor") return false;
        if (item.path().extension() != ".pack") continue;
        auto pack = item.path();
        auto index = pack;
        index.replace_extension(".idx");
        if (!fs::is_regular_file(pack) || !fs::is_regular_file(index)) return false;
        auto dest = fs::path(".git/objects/pack") / pack.filename();
        if (link(pack.c_str(), dest.c_str())) return false;
        if (link(index.c_str(), dest.replace_extension(".idx").c_str())) return false;
        ++count;
    }
    if (!count || !same_origin(git, fd) || !still_owner(fd)) return false;
    pid = fork();
    if (!pid) {
        execl(git, git, "fetch", "--quiet", "--atomic", "--tags", "--no-prune", "--no-write-fetch-head",
              "--no-recurse-submodules", "--no-auto-maintenance", db.c_str(),
              "refs/remotes/origin/*:refs/remotes/origin/*", "^refs/remotes/origin/HEAD", nullptr);
        _exit(127);
    }
    if (!success(pid)) return false;
    // This is the last destructive transition. Keep the shallow boundary
    // intact unless the live object database can traverse every ancestor
    // with that boundary ignored, including any commits made during fetch.
    wait_for_maintenance();
    Descriptor barrier{open(".git/shallow.lock", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600)};
    if (barrier.value < 0) return false;
    struct Unlock { ~Unlock() { unlink(".git/shallow.lock"); } } release;
    if (!valid_boundary() || !still_owner(fd)) return false;
    pid = fork();
    if (!pid) {
        setenv("GIT_NO_LAZY_FETCH", "1", 1);
        setenv("GIT_NO_REPLACE_OBJECTS", "1", 1);
        setenv("GIT_SHALLOW_FILE", "", 1);
        execl(git, git, "rev-list", "--quiet", "--objects", "--all", "--missing=error", tip.c_str(), nullptr);
        _exit(127);
    }
    if (!success(pid) || !valid_boundary() || !still_owner(fd)) return false;
    if (unlink(".git/shallow")) return false;
    std::fprintf(stderr, "Parallel history imported (%zu verified packs).\n", count);
    return true;
}

int finish(const char* git, int fd, const char* client = nullptr) {
    wait_for_maintenance();
    History state;
    if (!read_history(fd, state)) return 1;
    struct stat st{};
    const bool shallow = !lstat(".git/shallow", &st);
    if (shallow ? !S_ISREG(st.st_mode) : errno != ENOENT) return 1;
    // A manual unshallow is enough unless our own ref transaction failed.
    if (!shallow && !state.fetching)
        return still_owner(fd) && !unlink(marker) ? 0 : 1;
    if (!same_origin(git, fd)) {
        std::fprintf(stderr, "TachyonGit could not confirm the original remote. Complete history manually.\n");
        return 1;
    }
    if (client && shallow) {
        try {
            if (import_history(git, fd, client)) return unlink(marker) == 0 ? 0 : 1;
        } catch (...) {}
        std::fprintf(stderr, "Parallel import stopped. Retrying with Git.\n");
        if (!still_owner(fd) || !same_origin(git, fd)) return 1;
    }
    {
        // Git can remove .git/shallow before an atomic ref update fails.
        // Record the attempt under the existing flock before launching Git,
        // so a retry can finish the refs without recreating a boundary.
        if (!still_owner(fd) || (!state.fetching && pwrite(fd, "+", 1, state.url_line.size()) != 1))
            return 1;
        auto pid = fork();
        if (pid == 0) {
            // Keep the original clone's destinations even if the user edits
            // remote.origin.fetch or enables pruning while the job is pending.
            execl(git, git, "fetch", "--quiet", "--atomic",
                  shallow ? "--unshallow" : "--no-update-shallow", "--tags",
                  "--no-prune", "--refmap=", "--no-write-fetch-head", "--no-recurse-submodules",
                  "--no-auto-maintenance", "origin", "+refs/heads/*:refs/remotes/origin/*", nullptr);
            _exit(127);
        }
        if (!success(pid)) {
            // If the boundary is intact, a later manual unshallow still counts.
            if (!lstat(".git/shallow", &st) && still_owner(fd) && ftruncate(fd, state.url_line.size()))
                std::perror("tachyon: cannot reset history marker");
            return 1;
        }
    }
    if (!lstat(".git/shallow", &st) || errno != ENOENT || !still_owner(fd)) return 1;
    return unlink(marker) == 0 ? 0 : 1;
}
}

int hydrate(const char* git, const char* worktree, bool background, const char* client) {
    if (chdir(worktree)) return 1;
    // The worker may outlive the original directory name. Bind every Git
    // invocation to this checkout so Git never walks into a parent repo.
    if (setenv("GIT_DIR", ".git", 1) || setenv("GIT_WORK_TREE", ".", 1)) return 1;
    Descriptor lock{open(marker, O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)};
    if (lock.value < 0) return errno == ENOENT ? 0 : 1;
    struct stat st{};
    if (fstat(lock.value, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid()) return 1;
    int rc;
    do { rc = flock(lock.value, LOCK_EX | (background ? LOCK_NB : 0)); } while (rc && errno == EINTR);
    if (rc) return background && errno == EWOULDBLOCK ? 0 : 1;
    // A waiter can hold an open descriptor to an already completed job.
    if (!still_owner(lock.value)) return access(marker, F_OK) && errno == ENOENT ? 0 : 1;
    if (!background) return finish(git, lock.value);

    char temp[] = ".git/tachyon-history.log-XXXXXX";
    Descriptor log{mkstemp(temp)};
    if (log.value < 0) return 1;
    if (rename(temp, log_name)) { unlink(temp); return 1; }
    Descriptor input{open("/dev/null", O_RDONLY)};
    if (input.value < 0) return 1;
    auto pid = fork();
    if (pid < 0) return 1;
    if (pid > 0) return 0;
    // The inherited descriptor keeps flock held across the fork. Detach
    // all three streams, including the pipe the CLI uses to wait for us.
    if (setsid() < 0 || dup2(input.value, 0) < 0 || dup2(log.value, 1) < 0 ||
        dup2(log.value, 2) < 0) _exit(1);
    close(input.value);
    close(log.value);
    setenv("GIT_TERMINAL_PROMPT", "0", 1);
    setenv("GIT_ASKPASS", "/usr/bin/false", 1);
    int status = finish(git, lock.value, client);
    if (status) std::fprintf(stderr, "History download failed. A history command will retry.\n");
    else std::fprintf(stderr, "History download complete.\n");
    _exit(status);
}
} // namespace tachyon
