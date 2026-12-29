// C++23 / FTLC. Owns Git argv compatibility and the clone transaction.
// Only the companion process links host libraries.
#include <cerrno>
#include <fcntl.h>
#include <chrono>
#include <cstdio>
#include <csignal>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
#include <sys/wait.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using std::string;
using Args = std::vector<string>;

// Signal handlers must not perform filesystem cleanup. Wake the waiting
// parent by stopping its worker, then unwind the private stage normally.
volatile std::sig_atomic_t stopped = 0;
volatile std::sig_atomic_t worker = 0;
volatile std::sig_atomic_t checkout_worker = 0;
void cancel(int sig) {
    int saved = errno;
    stopped = sig;
    auto pid = worker;
    if (pid > 0) kill(pid, sig);
    pid = checkout_worker;
    if (pid > 0) kill(pid, sig);
    errno = saved;
}

string env(const char* key) {
    const char* s = std::getenv(key);
    return s ? s : "";
}

void trace(const string& msg) {
    if (!env("TACHYON_TRACE").empty()) std::fprintf(stderr, "tachyon: %s\n", msg.c_str());
}

string executable(const string& arg0) {
    if (arg0.find('/') != string::npos) return fs::canonical(arg0).string();
    const auto path = env("PATH");
    size_t at = 0;
    while (at <= path.size()) {
        auto colon = path.find(':', at);
        auto test = fs::path(path.substr(at, colon - at)) / arg0;
        if (access(test.c_str(), X_OK) == 0) return fs::canonical(test).string();
        if (colon == string::npos) break;
        at = colon + 1;
    }
    throw std::runtime_error("cannot locate executable");
}

std::vector<char*> arguments(const Args& args) {
    std::vector<char*> v;
    for (auto& s : args) v.push_back(const_cast<char*>(s.c_str()));
    v.push_back(nullptr);
    return v;
}

[[noreturn]] void replace(const Args& args) {
    auto av = arguments(args);
    execv(av[0], av.data());
    std::perror(av[0]);
    std::exit(127);
}

// Never ask a shell to interpret Git arguments or a ref supplied by a peer.
// Checkout and Git's reference work can run concurrently. Both workers
// are owned by the parent and must finish before the stage is published.
class Child {
    volatile std::sig_atomic_t& slot;
    int output = -1;
    pid_t pid = -1;

    int wait() {
        int status;
        pid_t result;
        do { result = waitpid(pid, &status, 0); } while (result == -1 && errno == EINTR);
        slot = 0;
        pid = -1;
        return result < 0 ? -1 : status;
    }

public:
    explicit Child(volatile std::sig_atomic_t& active) : slot(active) {}
    Child(const Child&) = delete;
    Child& operator=(const Child&) = delete;
    ~Child() {
        if (output >= 0) close(output);
        if (pid > 0) {
            kill(pid, SIGTERM);
            wait();
        }
    }

    void start(const Args& args) {
        if (stopped) throw std::runtime_error("clone cancelled");
        auto av = arguments(args);
        int fds[2];
        if (pipe(fds) < 0) throw std::runtime_error("pipe failed");
        output = fds[0];
        if (fcntl(output, F_SETFD, FD_CLOEXEC) != 0) {
            close(fds[1]);
            throw std::runtime_error("cannot protect pipe");
        }
        pid = fork();
        if (pid == 0) {
            // Until exec, a child inherits the parent's cancellation handler.
            // Never let it consume the signal and then launch a new command.
            std::signal(SIGINT, SIG_DFL);
            std::signal(SIGTERM, SIG_DFL);
            std::signal(SIGHUP, SIG_DFL);
            if (stopped) _exit(128 + stopped);
            close(output);
            if (dup2(fds[1], STDOUT_FILENO) < 0) _exit(127);
            if (fds[1] != STDOUT_FILENO) close(fds[1]);
            execv(av[0], av.data());
            _exit(127);
        }
        close(fds[1]);
        if (pid < 0) throw std::runtime_error("fork failed");
        slot = pid;
        if (stopped) kill(pid, stopped);
    }

    string finish() {
        string out;
        char block[16384];
        for (;;) {
            auto n = read(output, block, sizeof block);
            if (n < 0 && errno == EINTR) continue;
            if (!n) break;
            if (n < 0 || out.size() + n > 64 * 1024 * 1024)
                throw std::runtime_error("child output failed");
            out.append(block, n);
        }
        close(output);
        output = -1;
        int status = wait();
        if (stopped) throw std::runtime_error("clone cancelled");
        if (status == -1 || !WIFEXITED(status) || WEXITSTATUS(status) != 0)
            throw std::runtime_error("child command failed");
        return out;
    }
};

string run(const Args& args) {
    Child child(worker);
    child.start(args);
    return child.finish();
}

struct Clone {
    bool shallow = false, quiet = false, sparse = false, no_checkout = false;
    bool single = false, tags = true;
    bool deferred = false, background = false;
    string url, dest, filter, branch, action_sha;

    // The Action supplies an immutable revision and owns any fallback. Never
    // translate a rejected invocation into a clone of the default branch.
    bool parse_action(const Args& args) {
        action_sha = env("TACHYON_ACTION_SHA");
        if (action_sha.size() != 40 || action_sha == string(40, '0')) return false;
        for (char c : action_sha)
            if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f')) return false;
        if (args.size() < 5 || args[0] != "clone") return false;
        for (size_t i = 1; i + 2 < args.size(); ++i) {
            const auto& a = args[i];
            if (a == "--depth" && i + 3 < args.size() && args[i + 1] == "1") ++i;
            else if (a != "--depth=1" && a != "--no-tags" && a != "--no-checkout" &&
                     a != "-q" && a != "--quiet") return false;
        }
        if (!parse(args) || !shallow || tags || url != args[args.size()-2] || dest != args.back() ||
            dest.front() == '-' || !url.ends_with(".git")) return false;
        // The transport also checks the owner/repository character set
        // immediately before constructing the anonymous HTTPS endpoint.
        auto slash = url.rfind('/');
        if (slash <= string("https://github.com/").size()) return false;
        auto repo = url.substr(slash + 1, url.size() - slash - 5);
        return !repo.empty() && repo != "." && repo != "..";
    }

    bool parse(const Args& args) {
        for (size_t i = 1; i < args.size(); ++i) {
            const auto& a = args[i];
            if (a == "-q" || a == "--quiet") quiet = true;
            else if (a == "--no-checkout" || a == "-n") no_checkout = true;
            else if (a == "--no-progress" || a == "--no-local") continue;
            else if (a == "--no-tags") tags = false;
            else if (a == "--single-branch") single = true;
            else if (a == "--branch" || a == "-b" || a.starts_with("--branch=")) {
                if (!branch.empty()) return false;
                if (a.starts_with("--branch=")) branch = a.substr(9);
                else if (i + 1 < args.size()) branch = args[++i];
                if (branch.empty() || branch.front() == '-') return false;
            } else if (a == "--depth=1") shallow = true;
            else if (a == "--depth" && i + 1 < args.size() && args[i + 1] == "1") {
                shallow = true;
                ++i;
            } else if (a == "--sparse") sparse = true;
            else if ((a == "--filter=tree:0" || a == "--filter=blob:none") && filter.empty())
                filter = a.substr(9);
            else if (a.empty() || a[0] == '-') return false;
            else if (url.empty()) url = a;
            else if (dest.empty()) dest = a;
            else return false;
        }
        auto mode = env("TACHYON_WORKTREE_FIRST");
        if (!shallow && !single && tags && !sparse && !no_checkout && branch.empty() &&
            filter.empty() && (mode == "background" || mode == "parallel" || mode == "lazy" || mode == "1")) {
            deferred = shallow = true;
            background = mode == "background" || mode == "parallel";
        }
        single = single || shallow;
        if (!url.starts_with("https://github.com/") || (sparse && no_checkout)) return false;
        if (!filter.empty() && !(shallow && (sparse || no_checkout))) return false;
        if (dest.empty()) {
            auto path = url;
            if (path.ends_with('/')) path.pop_back();
            dest = path.substr(path.rfind('/') + 1);
            if (dest.ends_with(".git")) dest.resize(dest.size() - 4);
        }
        return !dest.empty() && dest != "." && dest != ".." && !fs::exists(dest)
               && !fs::is_symlink(fs::symlink_status(dest));
    }
};

struct Stage {
    string path;
    explicit Stage(const string& dest) {
        auto parent = fs::absolute(dest).parent_path();
        string pattern = (parent / ".tachyon-XXXXXX").string();
        if (!mkdtemp(pattern.data())) throw std::runtime_error("cannot create private staging directory");
        path = pattern;
    }
    Stage(const Stage&) = delete;
    ~Stage() {
        if (!path.empty()) {
            std::error_code ec;
            fs::remove_all(path, ec);
        }
    }
};

void put(const fs::path& path, const string& s, bool append = false) {
    std::ofstream stream(path, append ? std::ios::app : std::ios::trunc);
    stream.write(s.data(), s.size());
    stream.close();
    if (!stream) throw std::runtime_error("failed to write repository metadata");
}

string config_quote(const string& text) {
    string out = "\"";
    for (char c : text) {
        if (c == '\\' || c == '"') out += '\\';
        out += c;
    }
    return out + "\"";
}

// Wire format from tachyon-io is "object-id refname\n". The remote ref
// parser has already checked every name and verified the target pack indexes.
struct Refs {
    string head, branch, shallow, origin_head, verified;
    std::map<string, string> packed;

    explicit Refs(const string& records, const string& pin) {
        if (!pin.empty()) {
            head = pin;
            auto expected = pin + " pinned\n";
            if (records == expected + pin + " shallow\n") shallow = pin + "\n";
            else if (records != expected) throw std::runtime_error("incorrect pinned commit");
            return;
        }
        size_t pos = 0;
        while (pos < records.size()) {
            auto nl = records.find('\n', pos);
            if (nl == string::npos || nl - pos < 42 || records[pos + 40] != ' ')
                throw std::runtime_error("invalid reference record");
            auto id = records.substr(pos, 40);
            auto name = records.substr(pos + 41, nl - pos - 41);
            pos = nl + 1;
            if (name.starts_with("HEAD:refs/heads/")) {
                head = id;
                branch = name.substr(16);
            } else if (name.starts_with("origin:refs/heads/")) {
                origin_head = name.substr(18);
            } else if (name == "verified-closure") {
                verified = id;
            } else if (name == "shallow") {
                shallow += id + "\n";
            } else if (name.starts_with("refs/heads/")) {
                packed["refs/remotes/origin/" + name.substr(11)] = id;
            } else if (name.starts_with("refs/tags/")) {
                packed[name] = id;
            } else throw std::runtime_error("unexpected reference");
        }
        if (branch.empty() || head.empty() || packed["refs/remotes/origin/" + branch] != head)
            throw std::runtime_error("remote HEAD does not match its branch");
    }

    void store(const fs::path& dir, const Clone& spec) const {
        if (!shallow.empty()) put(dir / "shallow", shallow);
        if (!spec.action_sha.empty()) {
            put(dir / "config", "[remote \"origin\"]\n\turl = " + config_quote(spec.url) +
                "\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n\ttagOpt = --no-tags\n", true);
            return;
        }
        string text = "# pack-refs with: sorted \n";
        for (const auto& [name, id] : packed) text += id + " " + name + "\n";
        put(dir / "packed-refs", text);
        put(dir / "HEAD", "ref: refs/heads/" + branch + "\n");
        auto fetch = spec.single && !spec.deferred ? branch : string("*");
        string config = "[remote \"origin\"]\n\turl = " + config_quote(spec.url) +
            "\n\tfetch = " + config_quote("+refs/heads/" + fetch + ":refs/remotes/origin/" + fetch) + "\n";
        if (!spec.tags) config += "\ttagOpt = --no-tags\n";
        if (!spec.filter.empty())
            config += "\tpromisor = true\n\tpartialclonefilter = " + spec.filter + "\n";
        config += "[branch " + config_quote(branch) + "]\n\tremote = origin\n\tmerge = "
               + config_quote("refs/heads/" + branch) + "\n";
        put(dir / "config", config, true);
    }
};

void check_environment() {
    for (const auto* key : {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                            "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                            "GIT_TEMPLATE_DIR", "GIT_DEFAULT_HASH", "GIT_DEFAULT_REF_FORMAT",
                            "GIT_SSL_CAINFO", "GIT_SSL_CERT", "GIT_SSL_KEY", "GIT_PROXY_COMMAND",
                            "GIT_ALLOW_PROTOCOL", "GIT_SHALLOW_FILE", "GIT_NAMESPACE",
                            "GIT_INDEX_VERSION", "GIT_ATTR_SOURCE", "GIT_CONFIG", "GIT_SSL_CAPATH",
                            "GIT_HTTP_USER_AGENT", "GIT_HTTP_LOW_SPEED_LIMIT", "GIT_HTTP_LOW_SPEED_TIME",
                            "GIT_PROTOCOL_FROM_USER", "GIT_TRACE_CURL", "GIT_CURL_VERBOSE"})
        if (std::getenv(key)) throw std::runtime_error("Git environment requires stock Git");
}

void clone(const Clone& spec, const string& git, const string& io) {
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    auto prev = start;
    auto mark = [&](const char* phase) {
        if (env("TACHYON_TRACE") != "1") return;
        auto now = Clock::now();
        std::fprintf(stderr, "tachyon: phase %s %.6fs elapsed %.6fs\n", phase,
                     std::chrono::duration<double>(now-prev).count(),
                     std::chrono::duration<double>(now-start).count());
        prev = now;
    };
    check_environment();
    Stage stage(spec.dest);
    auto local = [&](const Args& sub) {
        Args cmd{git, "-C", stage.path};
        cmd.insert(cmd.end(), sub.begin(), sub.end());
        return run(cmd);
    };
    run({io, "check", git, stage.path, spec.url});
    local({"init", "--quiet"});
    if (access((stage.path + "/.git/hooks/post-checkout").c_str(), X_OK) == 0)
        throw std::runtime_error("template uses a checkout hook");
    if (spec.sparse) local({"sparse-checkout", "set", "--cone", "--sparse-index"});
    if (!spec.filter.empty()) local({"config", "core.repositoryformatversion", "1"});
    if (!spec.quiet) std::fprintf(stderr, "Cloning into '%s'...\n", spec.dest.c_str());
    mark("init");
    // Worktree-first needs only HEAD and its symbolic branch. Tags can be
    // numerous on long-lived repositories. Both history workers import them
    // explicitly, while an ordinary --depth=1 clone must retain tag following.
    const bool initial_tags = spec.tags && !spec.deferred;
    const bool pinned = !spec.action_sha.empty();
    const bool native = !spec.no_checkout && !spec.sparse && env("TACHYON_GIT_CHECKOUT").empty();
    const bool fuse = native && spec.shallow && spec.filter.empty() && env("TACHYON_FUSED") != "0" &&
        access((stage.path + "/.git/hooks/reference-transaction").c_str(), X_OK) != 0;
    auto records = pinned ? run({io, fuse ? "fetch-pin-fused" : "fetch-pin", git, stage.path, spec.url, spec.action_sha})
        : run({io, fuse ? "fetch-fused" : "fetch", git, stage.path, spec.url, spec.shallow ? "1" : "0",
               spec.filter, spec.sparse ? "1" : "0", spec.branch,
               spec.single ? "1" : "0", initial_tags ? "1" : "0"});
    mark("fetch-and-index");
    const bool ready = fuse && records.starts_with("checked-out\n");
    if (ready) records.erase(0, records.find('\n') + 1);
    Refs refs(records, spec.action_sha);
    refs.store(fs::path(stage.path) / ".git", spec);
    // The native reader starts from the immutable commit ID. It does not
    // need HEAD or the remote refs. Keep hooks and pinned verification serial.
    Child checkout(checkout_worker);
    const bool overlap = native && !ready && !pinned &&
        access((stage.path + "/.git/hooks/reference-transaction").c_str(), X_OK) != 0;
    if (overlap) {
        checkout.start({io, "checkout", stage.path, refs.head});
        trace("started checkout alongside ref checks");
    }
    const string reason = "clone: from " + spec.url;
    if (pinned) {
        local({"update-ref", "--no-deref", "-m", reason, "HEAD", refs.head});
        if (local({"rev-list", "-1", "--parents", "HEAD"}) != spec.action_sha + "\n" ||
            !local({"for-each-ref", "--count=1", "--format=%(refname)"}).empty())
            throw std::runtime_error("unexpected pinned checkout refs");
    } else local({"update-ref", "-m", reason, "HEAD", refs.head});
    if (!refs.origin_head.empty())
        local({"symbolic-ref", "-m", reason, "refs/remotes/origin/HEAD", "refs/remotes/origin/" + refs.origin_head});
    mark("refs");
    if (spec.filter.empty() && refs.verified != refs.head)
        local({"rev-list", "--objects", pinned ? "HEAD" : "--all", "--quiet", "--missing=error"});
    mark("connectivity");
    if (!spec.no_checkout) {
        bool done = ready;
        if (native && !ready) {
            auto result = overlap ? checkout.finish() : run({io, "checkout", stage.path, refs.head});
            done = result == "ok\n";
        }
        if (!done) local({"-c", "checkout.workers=4", "read-tree", "--reset", "-u", "HEAD"});
        // Porcelain includes staged and unstaged differences, checking both
        // the index against the pinned tree and the worktree against the index.
        if (pinned && !local({"status", "--porcelain=v1", "-z", "--untracked-files=normal",
                              "--ignore-submodules=none"}).empty())
            throw std::runtime_error("pinned checkout did not match its tree");
    }
    mark(overlap ? "checkout-wait" : "checkout");
    if (spec.deferred) {
        if (refs.shallow != refs.head + "\n")
            throw std::runtime_error("missing worktree-first boundary");
        put(fs::path(stage.path) / ".git/tachyon-history", spec.url + "\n");
    }
    run({io, "publish", stage.path, spec.dest});
    stage.path.clear();
    mark("publish");
    if (spec.deferred) {
        bool started = false;
        if (spec.background) {
            try {
                run({io, "hydrate", git, spec.dest, env("TACHYON_WORKTREE_FIRST")});
                started = true;
            } catch (...) {
                std::fprintf(stderr, "warning: background fetch could not start. History will load on demand.\n");
            }
        }
        if (!spec.quiet) std::fprintf(stderr, "Current files ready. History %s.\n",
                    started ? "is downloading in the background" : "will download on demand");
        trace(started ? "worktree ready, background download started" : "worktree ready, history deferred");
        return;
    }
    trace("clone complete");
}

// Only TachyonGit's own marker opts a checkout into automatic history.
// An explicit --depth clone must remain shallow even when using this client.
string pending_history(const Args& args) {
    if (std::getenv("GIT_NO_LAZY_FETCH") || std::getenv("GIT_DIR") ||
        std::getenv("GIT_WORK_TREE") || std::getenv("GIT_COMMON_DIR") ||
        std::getenv("GIT_OBJECT_DIRECTORY") || std::getenv("GIT_ALTERNATE_OBJECT_DIRECTORIES")) return {};
    size_t i = 0;
    fs::path cwd = ".";
    while (i < args.size()) {
        if (args[i] == "-C" && i + 1 < args.size()) {
            if (!args[i+1].empty()) cwd = cwd / args[i+1];
            i += 2;
        } else if (args[i] == "--no-pager" || args[i] == "-P" || args[i] == "--paginate" || args[i] == "-p") ++i;
        else break;
    }
    if (i == args.size()) return {};
    auto& op = args[i++];
    bool trigger = false;
    for (const auto* name : {"log", "shortlog", "blame", "annotate", "merge", "merge-base",
                            "checkout", "switch", "pull", "fetch", "push", "rebase", "revert",
                            "cherry-pick", "branch", "tag", "describe", "bisect", "rev-list",
                            "cherry", "format-patch", "range-diff", "whatchanged", "bundle", "worktree"})
        if (op == name) trigger = true;
    bool revisions = op == "show" || op == "rev-parse" || op == "diff" || op == "reset" ||
                     op == "cat-file" || op == "ls-tree" || op == "restore";
    if (!trigger && !revisions) return {};
    // Shell prompts and editors commonly use this local query on every
    // directory change. It only reads HEAD and needs no remote refs.
    if (op == "branch" && i + 1 == args.size() && args[i] == "--show-current") return {};
    // Restoring paths from the index and displaying a file at HEAD work
    // offline. A default show (including --stat) needs the parent tree.
    if (op == "checkout" && i < args.size() && args[i] == "--") return {};
    if (op == "show") trigger = true;
    bool has_object = false;
    for (; i < args.size(); ++i) {
        const auto& arg = args[i];
        if (arg == "--") break;
        if (arg == "--help" || arg == "-h" || arg == "--dry-run" || arg == "--unshallow" ||
            arg.starts_with("--depth") || arg.starts_with("--deepen") || arg.starts_with("--shallow-")) return {};
        if (op == "show" && !has_object && arg.starts_with("HEAD:") && i + 1 == args.size()) return {};
        if (!arg.starts_with('-')) has_object = true;
        if (revisions && (arg.find('~') != string::npos || arg.find('^') != string::npos ||
            arg.find("..") != string::npos || arg.starts_with("origin/") || arg.starts_with("refs/"))) trigger = true;
    }
    if (!trigger) return {};
    cwd = fs::canonical(cwd);
    while (true) {
        auto dir = cwd / ".git";
        if (fs::exists(dir)) {
            if (!fs::is_symlink(dir) && fs::is_directory(dir) && fs::exists(dir / "tachyon-history"))
                return cwd.string();
            break;
        }
        auto parent = cwd.parent_path();
        if (parent == cwd || parent.empty()) break;
        cwd = parent;
    }
    return {};
}
// Accelerate the first path lookup in an existing treeless repository. Git
// still owns the output format, pager, textconv, diagnostics and exit code.
void prepare_show(const Args& args, const string& git, const string& io) {
    if (std::getenv("GIT_NO_LAZY_FETCH") || std::getenv("GIT_NO_REPLACE_OBJECTS")) return;
    size_t cmd = 0;
    string cwd = ".";
    if (args.size() == 4 && args[0] == "-C" && !args[1].empty()) {
        cwd = args[1];
        cmd = 2;
    }
    if (args.size() != cmd + 2 || args[cmd] != "show" || !args[cmd + 1].starts_with("HEAD:")) return;
    auto path = args[cmd + 1].substr(5);
    if (path.empty() || path.starts_with('/') || path.starts_with("./") || path.starts_with("../")) return;
    auto dir = fs::path(cwd) / ".git";
    if (!fs::is_directory(dir) || fs::is_symlink(dir) || !fs::is_regular_file(dir / "shallow")) return;
    check_environment();
    auto config = [&](const string& name) {
        return run({git, "-C", cwd, "config", "--get", name});
    };
    if (config("remote.origin.partialclonefilter") != "tree:0\n" ||
        config("remote.origin.promisor") != "true\n") return;
    auto url = config("remote.origin.url");
    if (!url.starts_with("https://github.com/") || !url.ends_with('\n')) return;
    url.pop_back();
    auto head = run({git, "-C", cwd, "rev-parse", "--verify", "HEAD"});
    if (head.size() != 41 || head.back() != '\n') return;
    head.pop_back();
    run({io, "project", git, cwd, url, head, path});
}
} // namespace

int main(int argc, char** argv) {
    Args args(argv + 1, argv + argc);
    const bool pinned = std::getenv("TACHYON_ACTION_SHA") != nullptr;
    auto git = env("TACHYON_GIT");
    if (git.empty()) git = "/usr/bin/git";
    try {
        const auto self = executable(argv[0]);
        if (git[0] != '/' || fs::equivalent(git, self)) {
            std::fprintf(stderr, "fatal: TACHYON_GIT must identify a different Git executable by absolute path\n");
            return 128;
        }
        auto io = (fs::path(self).parent_path() / "tachyon-io").string();
        if (pinned && (args.empty() || args[0] != "clone"))
            throw std::runtime_error("pinned checkout requires clone");
        if (!args.empty() && env("TACHYON_DISABLE").empty() && access(io.c_str(), X_OK) == 0) {
            auto pending = pending_history(args);
            if (!pending.empty()) {
                try {
                    trace("waiting for complete history");
                    run({io, "hydrate", git, pending, "wait"});
                } catch (...) {
                    std::fprintf(stderr, "fatal: could not complete history. Check origin and retry the command.\n");
                    return 128;
                }
            }
            if (args[0] == "clone") {
                Clone spec;
                if (pinned ? spec.parse_action(args) : spec.parse(args)) {
                    std::signal(SIGINT, cancel);
                    std::signal(SIGTERM, cancel);
                    std::signal(SIGHUP, cancel);
                    clone(spec, git, io);
                    return 0;
                }
            } else if (args[0] == "index-pack" && args.size() == 5 &&
                       args[1] == "--no-rev-index" && args[2] == "-o" &&
                       !args[3].empty() && !args[4].starts_with('-') && args[4].ends_with(".pack")) {
                auto result = run({io, "index-id", args[4], args[3]});
                return std::fwrite(result.data(), 1, result.size(), stdout) == result.size() ? 0 : 1;
            } else if (args[0] == "show" || args[0] == "-C") {
                prepare_show(args, git, io);
            } else if (args[0] == "cat-file" || args[0] == "ls-tree" || args[0] == "rev-parse") {
                Args cmd{io, "read", git};
                cmd.insert(cmd.end(), args.begin(), args.end());
                replace(cmd);
            }
        }
    } catch (const std::exception& e) {
        trace(e.what());
    }
    if (stopped) return 128 + stopped;
    if (pinned) {
        std::fprintf(stderr, "fatal: could not complete pinned checkout\n");
        return 1;
    }
    trace("delegating to Git");
    args.insert(args.begin(), git);
    replace(args);
}
