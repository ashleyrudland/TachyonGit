// Host services for the FTLC client. This process owns the HTTPS connections,
// validates pack input, and performs the no-replace publication syscall.
#include "objects.hpp"
#include "checkout.hpp"
#include "fast_index.hpp"
#include "history.hpp"
#include "http.hpp"
#include "hydrate.hpp"
#include "transport.hpp"
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <functional>
#include <future>
#include <iostream>
#include <mutex>
#include <optional>
#include <semaphore>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_set>
#include <vector>
#include <fcntl.h>
#include <spawn.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#if defined(__linux__) && !defined(__FTLC__)
#include <linux/fs.h>
#include <sys/syscall.h>
#endif

extern char** environ;
namespace {
using namespace tachyon;
namespace fs = std::filesystem;
using std::string;
using std::string_view;
using List = std::vector<string>;
using Clock = std::chrono::steady_clock;
const auto start = Clock::now();

void require(bool test, const char* why) {
    if (!test) throw std::runtime_error(why);
}
void trace(const string& what) {
    if (std::getenv("TACHYON_TRACE"))
        std::fprintf(stderr, "tachyon: %.3fs %s\n", std::chrono::duration<double>(Clock::now()-start).count(),
                     what.c_str());
}
bool enabled(const char* variable) {
    auto value = std::getenv(variable);
    return value && string_view(value) == "1";
}

bool default_attributes() {
    auto home = std::getenv("HOME");
    auto xdg = std::getenv("XDG_CONFIG_HOME");
    auto config = xdg ? fs::path(xdg) : fs::path(home ? home : "") / ".config";
    return !fs::exists(config / "git/attributes") && !fs::exists("/etc/gitattributes") &&
           !fs::exists("/usr/local/etc/gitattributes");
}

void publish(const char* from, const char* to) {
    mode_t mask = umask(0);
    umask(mask);
    require(chmod(from, 0777 & ~mask) == 0, "cannot set checkout permissions");
#ifdef __APPLE__
    int rc = renamex_np(from, to, RENAME_EXCL);
#elif defined(__linux__) && defined(SYS_renameat2)
    int rc = syscall(SYS_renameat2, AT_FDCWD, from, AT_FDCWD, to, RENAME_NOREPLACE);
#else
    int rc = -1;
#endif
    require(rc == 0, "cannot publish without replacing destination");
}

void join(pid_t pid, int expected = 0) {
    int status;
    pid_t result;
    do { result = waitpid(pid, &status, 0); } while (result == -1 && errno == EINTR);
    require(result == pid && WIFEXITED(status) && WEXITSTATUS(status) == expected, "Git plumbing or policy check failed");
}

string git_output(const string& git, const string& cwd, List args, int expected, const string& index = {}) {
    List cmd{git, "-C", cwd};
    cmd.insert(cmd.end(), args.begin(), args.end());
    std::vector<char*> argv;
    for (auto& s : cmd) argv.push_back(s.data());
    argv.push_back(nullptr);
    int fds[2];
    require(pipe(fds) == 0, "pipe failed");
    auto child = fork();
    if (child == 0) {
        close(fds[0]);
        if (dup2(fds[1], 1) < 0) _exit(127);
        close(fds[1]);
        if (!index.empty() && setenv("GIT_INDEX_FILE", index.c_str(), 1)) _exit(127);
        execv(argv[0], argv.data());
        _exit(127);
    }
    close(fds[1]);
    if (child < 0) close(fds[0]);
    require(child > 0, "fork failed");
    // The checkout plan permits 128 MiB of paths plus a NUL per entry.
    // Regular configuration queries retain their much smaller output cap.
    const size_t limit = (index.empty() ? 4 : 129) * 1024 * 1024;
    string data;
    char buf[8192];
    ssize_t n;
    while ((n = read(fds[0], buf, sizeof buf)) != 0) {
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || static_cast<size_t>(n) > limit - data.size()) break;
        data.append(buf, n);
    }
    close(fds[0]);
    join(child, expected);
    require(n == 0, "failed to read Git output");
    return data;
}

// Only use anonymous direct HTTPS when doing so respects the user's Git config.
// Ask Git to resolve includes, url.*.insteadOf and URL-scoped HTTP options.
void check(const string& git, const string& cwd, const string& url, bool existing = false) {
    auto query = [&](List args, int expected = 0) {
        return git_output(git, cwd, std::move(args), expected);
    };
    // Git expands includes and environment overrides. Decide from the
    // resolved key names whether the URL-specific lookups can match.
    bool check_url = existing, check_http = existing;
    auto keys = query({"config", "--null", "--list", "--name-only"});
    size_t begin = 0;
    while (begin < keys.size()) {
        auto end = keys.find('\0', begin);
        require(end != string::npos, "invalid config record");
        auto key = string_view(keys).substr(begin, end - begin);
        begin = end + 1;
        if (key.starts_with("url.") || key.starts_with("remote.")) check_url = true;
        if (key.starts_with("http.")) check_http = true;
        if (existing && (key == "remote.origin.url" || key == "remote.origin.fetch" ||
            key == "remote.origin.promisor" || key == "remote.origin.partialclonefilter" ||
            (key.starts_with("branch.") && (key.ends_with(".remote") || key.ends_with(".merge")))))
            continue;
        for (string_view prefix : {"protocol.", "clone.", "transfer.", "fetch.",
                                   "index.", "feature.", "branch.", "checkout.", "core.eol",
                                   "core.safecrlf", "core.vfs", "core.sharedrepository",
                                   "fsck.", "filter.", "includeif.", "remote.origin.", "submodule.",
                                   "urlmatch.", "init.templatedir", "init.defaultobjectformat",
                                   "init.defaultrefformat", "hook.", "core.hookspath", "core.attributesfile",
                                   "core.autocrlf", "core.symlinks", "core.sparsecheckout",
                                   "core.fsmonitor", "core.alternaterefscommand", "core.worktree"})
            require(!key.starts_with(prefix), "nonstandard Git configuration");
    }
    if (check_url)
        require(query({"ls-remote", "--get-url", url}) == url + "\n", "URL rewrite configured");
    // URL-scoped options still use Git's own matching and precedence.
    if (check_http) query({"config", "--get-urlmatch", "http", url}, 1);
}

// The pipe bounds memory and overlaps HTTP, zlib, verification and writes.
// Protect pipe creation through spawn on Darwin, where pipe2 is unavailable.
struct Indexer {
    int input = -1;
    pid_t pid = -1;
    Indexer(const string& git, const string& cwd, bool parallel, bool promisor = false, bool fix_thin = false) {
        static std::mutex spawn_lock;
        std::lock_guard lock(spawn_lock);
        int fds[2];
        require(pipe(fds) == 0, "cannot open pack pipe");
        posix_spawn_file_actions_t actions;
        bool init = posix_spawn_file_actions_init(&actions) == 0;
        List cmd{git, "-C", cwd, "index-pack", "--stdin", parallel ? "--threads=2" : "--threads=5"};
        if (promisor) cmd.push_back("--promisor");
        if (fix_thin) cmd.push_back("--fix-thin");
        std::vector<char*> argv;
        for (auto& s : cmd) argv.push_back(s.data());
        argv.push_back(nullptr);
        bool ok = init && fcntl(fds[1], F_SETFD, FD_CLOEXEC) == 0 &&
            posix_spawn_file_actions_adddup2(&actions, fds[0], STDIN_FILENO) == 0 &&
            posix_spawn_file_actions_addclose(&actions, fds[0]) == 0 &&
            posix_spawn_file_actions_addopen(&actions, STDOUT_FILENO, "/dev/null", O_WRONLY, 0) == 0 &&
            posix_spawn(&pid, git.c_str(), &actions, nullptr, argv.data(), environ) == 0;
        if (init) posix_spawn_file_actions_destroy(&actions);
        close(fds[0]);
        if (!ok) close(fds[1]);
        require(ok, "cannot spawn index-pack");
        input = fds[1];
    }
    Indexer(const Indexer&) = delete;
    ~Indexer() {
        if (input >= 0) close(input);
        if (pid > 0) while (waitpid(pid, nullptr, 0) == -1 && errno == EINTR) {}
    }
    void finish() {
        close(input);
        input = -1;
        auto child = pid;
        pid = -1;
        join(child);
    }
};

string hex(string_view id) {
    const char* digits = "0123456789abcdef";
    string result;
    result.reserve(40);
    for (unsigned char c : id) {
        result += digits[c >> 4];
        result += digits[c & 15];
    }
    return result;
}

// Keep raw packs in the private stage. On an unsupported format, replay the
// same bytes through Git's indexer without another GitHub request.
template<class Download>
bool acquire(const string& git, const string& cwd, bool parallel, Download download,
             PackGraph* graph = nullptr, const std::shared_future<void>& bases = {},
             BlobSink* sink = nullptr, bool pipeline = false) {
    if (enabled("TACHYON_GIT_INDEX") && !bases.valid()) {
        if (graph) graph->invalidate();
        Indexer index(git, cwd, parallel);
        download(index.input, nullptr);
        index.finish();
        return false;
    }
    auto directory = fs::path(cwd) / ".git/objects/pack";
    auto pattern = (directory / "incoming-XXXXXX").string();
    int fd = mkstemp(pattern.data());
    require(fd >= 0, "cannot create temporary pack");
    struct Temp {
        int fd;
        string name;
        ~Temp() { close(fd); unlink(name.c_str()); }
    } tmp{fd, pattern};
    require(fcntl(fd, F_SETFD, FD_CLOEXEC) == 0, "cannot protect pack descriptor");
    std::unique_ptr<PacketIndex> packets;
    auto transfer = [&] {
        if (sink && pipeline) packets = std::make_unique<PacketIndex>(fd, *sink);
        download(fd, packets.get());
    };
    try {
        transfer();
    } catch (const InterruptedTransfer&) {
        // Join the old reader before reusing its descriptor. Completed blobs
        // are private and addressed by verified ID. The replacement pack
        // must still provide a connected, independently verified checkout.
        packets.reset();
        if (!std::getenv("TACHYON_ACTION_SHA") || ftruncate(fd, 0) || lseek(fd, 0, SEEK_SET) < 0)
            throw;
        trace("retrying interrupted pack");
        transfer();
    }
    auto length = lseek(fd, 0, SEEK_END);
    char sum[20];
    require(length >= 32 && pread(fd, sum, 20, length - 20) == 20, "missing pack checksum");
    auto base = directory / ("pack-" + hex({sum, 20}));
    auto idx = base.string() + ".idx";
    bool indexed = packets ? packets->finish(pattern, idx) :
        !enabled("TACHYON_GIT_INDEX") && index_pack(pattern, idx, graph, sink);
    if (indexed) {
        require(fchmod(fd, 0444) == 0 && link(pattern.c_str(), (base.string() + ".pack").c_str()) == 0,
                "cannot install verified pack");
        trace("native index " + std::to_string(length) + " bytes");
        if (packets) trace("packet index " + std::to_string(packets->early_blobs()) + " early blobs");
        return true;
    }
    if (graph) graph->invalidate();
    if (bases.valid()) bases.get();
    trace(bases.valid() ? "resolving external deltas" : "replaying pack through Git index-pack");
    require(lseek(fd, 0, SEEK_SET) == 0, "cannot rewind temporary pack");
    Indexer index(git, cwd, parallel, false, bases.valid());
    std::array<char, 65536> buf;
    for (;;) {
        auto n = read(fd, buf.data(), buf.size());
        if (n < 0 && errno == EINTR) continue;
        require(n >= 0, "cannot read temporary pack");
        if (!n) break;
        for (ssize_t sent = 0; sent < n;) {
            auto w = write(index.input, buf.data() + sent, n - sent);
            if (w < 0 && errno == EINTR) continue;
            require(w > 0, "cannot forward temporary pack");
            sent += w;
        }
    }
    index.finish();
    return false;
}

// In a treeless clone, an explicit want is exempt from the server's tree:0
// traversal filter. Fetch one directory per level, never the sibling trees.
// The requested path is used only to compare tree entries, never for disk I/O.
void prefetch(const string& git, const string& cwd, const string& url,
              const string& head, string_view path, bool existing = false) {
    const auto dir = fs::path(cwd) / ".git";
    require(path.size() <= 4096 && std::count(path.begin(), path.end(), '/') < 32,
            "invalid projection path");
    auto commit = read_object(dir, head);
    require(commit.type == "commit" && commit.data.starts_with("tree ") &&
            commit.data.size() >= 46 && commit.data[45] == '\n', "invalid commit");
    auto request = [&](const string& id) {
        Remote explicit_want;
        explicit_want.head = id;
        if (existing) {
            try {
                (void)read_object(dir, id);
                return;
            } catch (const std::runtime_error&) {
                // A missing object is expected in a promisor repository.
            }
            // An existing store is shared with other processes. Git handles
            // its pack locks, collision checks and promisor marker ordering.
            Indexer index(git, cwd, false, true);
            fetch_pack(url, explicit_want, false, index.input, "tree:0");
            index.finish();
        } else {
            acquire(git, cwd, false, [&](int fd, PacketIndex*) { fetch_pack(url, explicit_want, false, fd, "tree:0"); });
        }
    };
    string oid = commit.data.substr(5, 40);
    while (!path.empty()) {
        auto slash = path.find('/');
        auto component = path.substr(0, slash);
        require(!component.empty() && component != "." && component != "..", "invalid path component");
        request(oid);
        auto tree = read_object(dir, oid);
        require(tree.type == "tree", "expected explicit tree");
        string_view rest(tree.data);
        bool matched = false;
        while (!rest.empty()) {
            auto space = rest.find(' '), nul = rest.find('\0');
            require(space < nul && nul < rest.size() && rest.size() - nul >= 21, "invalid tree");
            if (rest.substr(space + 1, nul - space - 1) == component) {
                auto mode = rest.substr(0, space);
                oid = hex(rest.substr(nul + 1, 20));
                if (slash == path.npos) {
                    if (mode == "100644" || mode == "100755" || mode == "120000") {
                        request(oid);
                        require(read_object(dir, oid).type == "blob", "missing requested blob");
                        trace("prefetched file");
                    }
                    return;
                }
                if (mode != "40000") return;
                matched = true;
                break;
            }
            rest.remove_prefix(nul + 21);
        }
        if (!matched) return;  // A missing path is still a valid partial clone.
        path.remove_prefix(slash + 1);
    }
}

// In breadth-first order, each directory owns a contiguous range of new
// blobs. A shared child tree must not pull a second copy of its descendants.
struct Subtree {
    string oid;
    size_t parent, first = 0, last = 0, unique = 0, repeats = 0;
    bool shared = false, covered = false;
};

List blobs(const fs::path& dir, const string& head, bool only_root,
           std::vector<Subtree>* trees, std::set<string>* attributes) {
    auto commit = read_object(dir, head);
    require(commit.type == "commit" && commit.data.starts_with("tree ") &&
            commit.data.size() > 45 && commit.data[45] == '\n', "invalid commit");
    std::deque<string> pending{commit.data.substr(5, 40)};
    if (trees) trees->push_back({pending.front(), 0});
    size_t current = 0;
    std::unordered_set<string> seen;
    List result;
    while (!pending.empty()) {
        // A single directory level can exceed the object reader's per-call
        // expansion budget. Bound each decode without retaining the whole
        // level of inflated tree bodies. Keep breadth-first request order.
        List batch;
        const auto count = std::min<size_t>(pending.size(), 256);
        batch.reserve(count);
        for (size_t i = 0; i < count; ++i) {
            batch.push_back(std::move(pending.front()));
            pending.pop_front();
        }
        for (const auto& tree : read_objects(dir, batch)) {
            require(tree.type == "tree", "expected tree");
            auto first = result.size();
            string_view rest(tree.data);
            while (!rest.empty()) {
                auto space = rest.find(' '), nul = rest.find('\0');
                require(space < nul && nul < rest.size() && rest.size() - nul >= 21, "invalid tree entry");
                auto mode = rest.substr(0, space);
                auto id = rest.substr(nul + 1, 20);
                if (attributes && mode != "40000" && mode != "160000" &&
                    rest.substr(space + 1, nul - space - 1) == ".gitattributes")
                    attributes->insert(hex(id));
                rest.remove_prefix(nul + 21);
                // Keep exact binary IDs for deduplication. Only format an ID
                // once it needs to cross the reader or wire boundary.
                if (mode == "160000") continue;
                if (!seen.emplace(id).second) {
                    if (trees) {
                        if (mode == "40000") (*trees)[current].shared = true;
                        else ++(*trees)[current].repeats;
                    }
                    continue;
                }
                require(seen.size() < 2000000, "tree too large to shard");
                if (mode == "40000") {
                    if (only_root) continue;
                    pending.push_back(hex(id));
                    if (trees) trees->push_back({pending.back(), current});
                } else result.push_back(hex(id));
            }
            if (trees) {
                auto& node = (*trees)[current++];
                node.first = first;
                node.last = result.size();
                node.unique = node.last - first;
            }
        }
    }
    return result;
}

std::vector<Batch> frontier(const List& needed, std::vector<Subtree>& trees, size_t lanes) {
    // Roll up distinct blob counts without recursion. Tree wants include all
    // descendants, so split shared subtrees and limit duplicate blob traffic.
    for (size_t i = trees.size(); i-- > 1;) {
        const auto& child = trees[i];
        auto& parent = trees[child.parent];
        parent.unique += child.unique;
        parent.repeats += child.repeats;
        parent.shared |= child.shared;
    }
    // Send full waves of requests, targeting at most 32k distinct blobs per
    // pack on average. Keep each subtree small enough to spread the load.
    const size_t count = ((needed.size() - 1) / (32000 * lanes) + 1) * lanes;
    const size_t cap = std::min<size_t>(1024, needed.size() / (4 * count));
    std::vector<std::pair<size_t, const string*>> requests;
    for (auto& tree : trees) {
        tree.covered = trees[tree.parent].covered;
        if (tree.covered || !tree.unique) continue;
        if (!tree.shared && tree.unique > 1 && tree.unique <= cap && tree.repeats <= tree.unique / 8) {
            requests.emplace_back(tree.unique + tree.repeats, &tree.oid);
            tree.covered = true;
        } else {
            for (size_t i = tree.first; i < tree.last; ++i)
                requests.emplace_back(1, &needed[i]);
        }
        if (requests.size() > count * 8000) return {};
    }
    if (requests.size() >= needed.size() / 2) return {};
    std::sort(requests.begin(), requests.end(), [](auto a, auto b) { return a.first > b.first; });
    std::vector<Batch> groups(count);
    std::vector<size_t> load(count);
    for (const auto& [weight, id] : requests) {
        auto i = std::min_element(load.begin(), load.end()) - load.begin();
        if (groups[i].wants.size() == 8000) return {};
        groups[i].wants.push_back(*id);
        load[i] += weight;
    }
    trace("frontier " + std::to_string(requests.size()) + " wants for " +
          std::to_string(needed.size()) + " blobs");
    return groups;
}

size_t limit(const char* option, size_t fallback, size_t maximum) {
    auto s = std::getenv(option);
    if (!s) return fallback;
    auto end = s + std::strlen(s);
    size_t value{};
    auto [p, ec] = std::from_chars(s, end, value);
    return ec == std::errc{} && p == end && value && value <= maximum ? value : fallback;
}

void receive(const string& git, const string& cwd, const string& url, bool shallow,
             const string& filter, bool sparse, const string& branch, bool single, bool tags,
             const string& pin = {}, bool fuse = false) {
    std::signal(SIGPIPE, SIG_IGN);
    Remote remote;
    if (pin.empty()) remote = advertise(url, single && branch.empty(), tags);
    else remote.head = pin;  // Direct want, independent of moving branches and tags.
    const auto default_branch = remote.branch;
    if (!branch.empty()) {
        // A tag or a detached HEAD requires different checkout/reflog rules.
        auto name = "refs/heads/" + branch;
        require(remote.refs.contains(name), "not an advertised branch");
        remote.branch = name;
        remote.head = remote.refs.at(name);
    }
    if (single) {
        std::erase_if(remote.refs, [&](const auto& ref) {
            return ref.first.starts_with("refs/heads/") && ref.first != remote.branch;
        });
    }
    require(!remote.refs.contains("refs/heads/HEAD"), "ambiguous origin/HEAD");
    if (pin.empty()) trace("received " + std::to_string(remote.refs.size()) + " refs");
    else trace("fetching pinned commit");
    const fs::path dir = fs::path(cwd) / ".git";
    const auto packs = dir / "objects/pack";
    require(fs::is_directory(packs) && !fs::is_symlink(packs), "unsupported Git object database");
    size_t lanes = limit("TACHYON_LANES", shallow ? 4 : 8, 8);
    std::vector<Batch> groups;
    if (!single && lanes > 1) groups = history(remote, limit("TACHYON_RANGES", 2 * lanes, 32));
    std::optional<PackGraph> graph;
    if (!shallow && filter.empty() && !enabled("TACHYON_GIT_VERIFY")) graph.emplace();
    PackGraph* proof = graph ? &*graph : nullptr;
    List boundary;
    std::unique_ptr<CheckoutWriter> writer;
    std::atomic<bool> native_packs{true};
    if (groups.empty()) {
        // GitHub refuses tree:N for N>0. Get all directory metadata together,
        // then ask for just the missing blobs in bounded batches.
        bool separate = shallow && (filter.empty() ? lanes > 1 : sparse);
        acquire(git, cwd, false, [&](int fd, PacketIndex*) {
            boundary = fetch_pack(url, remote, shallow, fd, separate ? "blob:none" : filter, single, tags);
            trace("received primary pack");
        }, proof);
        if (!sparse && filter == "tree:0") {
            if (const char* path = std::getenv("TACHYON_PREFETCH"); path && *path)
                prefetch(git, cwd, url, remote.head, path);
        }
        if (separate) {
            std::vector<Subtree> trees;
            std::set<string> attributes;
            const bool stream = !pin.empty() && enabled("TACHYON_ACTION_STREAM");
            const bool use_trees = !stream && !pin.empty() && enabled("TACHYON_ACTION_FRONTIER");
            List needed;
            if (fuse && !sparse && filter.empty() && !stream && !use_trees &&
                !enabled("TACHYON_GIT_INDEX") && default_attributes())
                writer = plan_checkout(cwd, remote.head, needed);
            if (!writer)
                needed = blobs(dir, remote.head, !filter.empty(), use_trees ? &trees : nullptr,
                               stream ? &attributes : nullptr);
            // checkout-index can cache missing conversion rules. Request them
            // first, even if the same content also appears under another name.
            if (!attributes.empty() && attributes.size() <= 8000)
                std::erase_if(needed, [&](const string& id) { return attributes.contains(id); });
            else
                attributes.clear();
            if (use_trees && needed.size() >= 4096) groups = frontier(needed, trees, lanes);
            if (groups.empty() && !needed.empty()) {
                constexpr size_t max_wants = 8000;
                size_t stripe = 1;
                size_t count = (needed.size() + max_wants - 1) / max_wants;
                if (!pin.empty() && enabled("TACHYON_ACTION_TUNE")) {
                    // A tiny snapshot rarely pays for eight new TLS connections.
                    // Count unique blobs, not paths or the size of the history.
                    lanes = std::min(lanes, (needed.size() + 511) / 512);
                    if (needed.size() >= 4096) {
                        // Keep neighboring files together for server-side deltas.
                        // Fill the final wave evenly instead of stranding one lane.
                        stripe = 32;
                        count = (count + lanes - 1) / lanes * lanes;
                    }
                }
                count = std::max(count, lanes);
                groups.resize(std::min(count, needed.size()));
                for (size_t i = 0; i < needed.size(); ++i)
                    groups[(i / stripe) % groups.size()].wants.push_back(std::move(needed[i]));
            }
            if (!attributes.empty())
                groups.insert(groups.begin(), Batch{List(attributes.begin(), attributes.end()), {}});
        }
    }
    if (!groups.empty()) {
        trace("fetching " + std::to_string(groups.size()) + " batches over " + std::to_string(lanes) + " lanes");
        // In the thin experiment a range may reference objects in an earlier
        // one. Start downloads oldest first to avoid cyclic waits, and only
        // ask Git to repair a thin pack after all its bases are on disk.
        const char* mode = std::getenv("TACHYON_HISTORY");
        const bool thin = !shallow && mode && string_view(mode) == "thin";
        std::vector<std::promise<void>> completed(thin ? groups.size() : 0);
        std::vector<std::shared_future<void>> ready;
        for (auto& promise : completed) ready.push_back(promise.get_future().share());
        std::atomic<size_t> next{0};
        const auto setting = std::getenv("TACHYON_PACKETS");
        const bool pipeline = writer && (!setting || string_view(setting) != "0");
        // A lane becomes available as soon as the response ends. At most
        // one extra wave can still be finishing checksums, deltas and writes.
        std::counting_semaphore<8> downloads(lanes);
        struct Slot {
            std::counting_semaphore<8>* pool;
            explicit Slot(std::counting_semaphore<8>* p) : pool(p) { if (pool) pool->acquire(); }
            ~Slot() { if (pool) pool->release(); }
        };
        auto work = [&]() {
            for (;;) {
                size_t slot = next++;
                if (slot >= groups.size()) return;
                // Newer ranges generally include larger trees. Start those
                // first. Each worker takes the next range as soon as it is idle.
                size_t n = shallow || thin ? slot : groups.size() - slot - 1;
                const auto& task = groups[n];
                try {
                    auto bases = thin && n ? ready[n-1] : std::shared_future<void>{};
                    bool native = acquire(git, cwd, true, [&](int fd, PacketIndex* packets) {
                        Slot slot(pipeline ? &downloads : nullptr);
                        std::function<void(size_t)> progress;
                        if (packets) progress = [packets](size_t bytes) { packets->advance(bytes); };
                        fetch_objects(url, task.wants, fd, task.haves, thin, progress);
                    }, proof, bases, native_packs ? writer.get() : nullptr, pipeline);
                    if (!native && writer) {
                        native_packs = false;
                        writer->cancel();
                    }
                    if (bases.valid()) bases.get();
                    if (thin) completed[n].set_value();
                } catch (...) {
                    if (thin) completed[n].set_exception(std::current_exception());
                    throw;
                }
                trace("indexed batch " + std::to_string(n + 1));
            }
        };
        std::vector<std::future<void>> workers;
        auto jobs = std::min(pipeline ? 2 * lanes : lanes, groups.size());
        for (size_t i = 1; i < jobs; ++i)
            workers.push_back(std::async(std::launch::async, work));
        work();
        for (auto& w : workers) w.get();
    }

    // Never commit speculative writes from an indexer that had to replay a
    // pack through Git. Roll back before returning to the normal checkout.
    if (writer && native_packs) {
        auto convert = [&](List args) {
            return git_output(git, cwd, std::move(args), 0, fs::absolute(dir / "index.lock").string());
        };
        if (writer->finish(convert)) std::cout << "checked-out\n";
    }
    writer.reset();
    if (!pin.empty()) {
        // A want can name an arbitrary object. Verify the exact object and
        // type before writing HEAD, even when fetching a single unfiltered pack.
        require(read_object(dir, pin).type == "commit", "pin is not a commit");
        std::cout << pin << " pinned\n";
        for (const auto& oid : boundary) std::cout << oid << " shallow\n";
        require(bool(std::cout.flush()), "pin output failed");
        return;
    }

    // Resolve tag presence by scanning the sorted name table of each v2
    // pack index once. A shallow clone follows only tags whose objects arrived.
    std::unordered_set<string> wanted, found;
    for (const auto& [name, id] : remote.refs) wanted.insert(id);
    for (const auto& entry : fs::directory_iterator(packs)) {
        auto path = entry.path();
        if (path.extension() != ".idx") continue;
        std::ifstream in(path, std::ios::binary);
        std::array<unsigned char, 1032> header;
        in.read(reinterpret_cast<char*>(header.data()), header.size());
        require(in && std::memcmp(header.data(), "\377tOc\0\0\0\2", 8) == 0, "expected v2 pack index");
        size_t count = 0;
        for (int i = 1028; i < 1032; ++i) count = count * 256 + header[i];
        std::array<char, 20> id;
        for (size_t i = 0; i < count && found.size() < wanted.size(); ++i) {
            in.read(id.data(), 20);
            require(bool(in), "truncated index");
            auto key = hex({id.data(), id.size()});
            if (wanted.contains(key)) found.insert(std::move(key));
        }
        if (!filter.empty()) {
            std::ofstream marker(path.replace_extension(".promisor"));
            marker.close();
            require(bool(marker), "cannot record promisor pack");
        }
    }
    require(found.contains(remote.head) && (single || found.size() == wanted.size()),
            "missing remote tips");
    trace("verified advertised tips");
    if (proof && proof->complete()) {
        std::cout << remote.head << " verified-closure\n";
        trace("verified graph during indexing");
    }
    std::cout << remote.head << " HEAD:" << remote.branch << '\n';
    if (remote.refs.contains(default_branch))
        std::cout << remote.refs.at(default_branch) << " origin:" << default_branch << '\n';
    for (auto& oid : boundary) std::cout << oid << " shallow\n";
    for (const auto& [name, id] : remote.refs)
        if (found.contains(id)) std::cout << id << ' ' << name << '\n';
    require(bool(std::cout.flush()), "ref output failed");
}
} // namespace

int main(int argc, char** argv) {
    try {
        require(argc >= 2, "missing helper command");
        string mode = argv[1];
        if (mode == "hydrate" && argc == 5) {
            const auto client = fs::canonical(argv[0]).parent_path() / "tachyon";
            bool parallel = string_view(argv[4]) == "parallel";
            return tachyon::hydrate(argv[2], argv[3], parallel || string_view(argv[4]) == "background",
                                    parallel ? client.c_str() : nullptr);
        }
        if (mode == "project" && argc == 7) {
            std::signal(SIGPIPE, SIG_IGN);
            check(argv[2], argv[3], argv[4], true);
            prefetch(argv[2], argv[3], argv[4], argv[5], argv[6], true);
            return 0;
        }
        if ((mode == "index" || mode == "index-id") && argc == 4) {
            if (!tachyon::index_pack(argv[2], argv[3])) return 1;
            if (mode == "index-id") {
                // Git prints the verified pack ID, stored before the index checksum.
                std::ifstream idx(argv[3], std::ios::binary);
                char id[20];
                idx.seekg(-40, std::ios::end);
                idx.read(id, sizeof id);
                require(bool(idx), "cannot read published pack ID");
                std::cout << hex({id, sizeof id}) << '\n';
                trace("native index-pack");
            }
            return 0;
        }
        if (mode == "checkout" && argc == 4) {
            if (default_attributes() && tachyon::checkout(argv[2], argv[3])) {
                trace("native checkout");
                std::cout << "ok\n";
            } else trace("using Git checkout for repository semantics");
            return 0;
        }
        if (mode == "read" && argc >= 4) {
            if (auto code = tachyon::try_read_command({argv + 3, argv + argc})) {
                trace("native object reader");
                return *code;
            }
            trace("delegating read to Git");
            execv(argv[2], argv + 2);
            return 127;
        } else if (mode == "check" && argc == 5) check(argv[2], argv[3], argv[4]);
        else if ((mode == "fetch-pin" || mode == "fetch-pin-fused") && argc == 6) {
            auto pin = std::getenv("TACHYON_ACTION_SHA");
            require(pin && *pin && string_view(pin) == argv[5], "missing or inconsistent pin");
            receive(argv[2], argv[3], argv[4], true, "", false, "", true, false, pin, mode == "fetch-pin-fused");
        }
        else if ((mode == "fetch" || mode == "fetch-fused") && argc == 11)
            receive(argv[2], argv[3], argv[4], string_view(argv[5]) == "1", argv[6], string_view(argv[7]) == "1",
                    argv[8], string_view(argv[9]) == "1", string_view(argv[10]) == "1", {}, mode == "fetch-fused");
        else if (mode == "publish" && argc == 4) publish(argv[2], argv[3]);
        else throw std::runtime_error("invalid helper invocation");
        return 0;
    } catch (const std::exception& e) {
        trace(e.what());
        return 1;
    }
}
