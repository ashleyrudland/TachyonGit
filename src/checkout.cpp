#include "checkout.hpp"
#include "objects.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <sstream>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include "digest.hpp"
#ifdef __APPLE__
#include <sys/clonefile.h>
#include <sys/mount.h>
#endif

namespace tachyon {
namespace {
namespace fs = std::filesystem;
using Bytes = std::string_view;
constexpr size_t MiB = 1024 * 1024;
constexpr unsigned regular = 0100644, executable = 0100755;
constexpr unsigned symlink_mode = 0120000, gitlink = 0160000;

struct Fallback {};
void check(bool ok) {
    if (!ok) throw Fallback{};
}

struct FD {
    int fd;
    explicit FD(int value) : fd(value) { check(fd >= 0); }
    FD(const FD&) = delete;
    FD& operator=(const FD&) = delete;
    ~FD() { if (fd >= 0) close(fd); }
    void finish() { check(close(std::exchange(fd, -1)) == 0); }
};

constexpr int directory_flags = O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW;
constexpr int new_file = O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL | O_NOFOLLOW;

void write_all(int fd, Bytes data) {
    while (!data.empty()) {
        auto n = write(fd, data.data(), data.size());
        if (n < 0 && errno == EINTR) continue;
        check(n > 0);
        data.remove_prefix(static_cast<size_t>(n));
    }
}

// Hold only the current parent descriptor per worker. Resolve each component
// without following links, including during rollback after a failed checkout.
class Parent {
    int root_;
    int fd_ = -1;
    std::string path_;

public:
    explicit Parent(int root) : root_(root) {}
    Parent(const Parent&) = delete;
    Parent& operator=(const Parent&) = delete;
    ~Parent() { if (fd_ >= 0) close(fd_); }

    int create(const std::string& path, unsigned mode, bool direct) {
#if defined(__linux__) && (defined(__aarch64__) || defined(__x86_64__))
        if (direct) {
            // openat2 checks every component in one kernel lookup. FTLC
            // does not ship Linux UAPI headers. Both targets use syscall 437.
            constexpr uint64_t no_symlinks = 0x04, beneath = 0x08;
            const uint64_t how[] = {new_file, mode, no_symlinks | beneath};
            int fd = static_cast<int>(syscall(437L, static_cast<long>(root_), path.c_str(), how, sizeof how));
            if (fd >= 0 || (errno != ENOSYS && errno != EPERM && errno != EINVAL)) return fd;
        }
#elif defined(__APPLE__) && defined(__FTLC__)
        if (direct) return tg_create_beneath(root_, path.c_str(), mode);
#elif defined(__APPLE__) && defined(O_NOFOLLOW_ANY)
        if (direct) return openat(root_, path.c_str(), O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL | O_NOFOLLOW_ANY, mode);
#else
        (void)direct;
#endif
        auto [dir, name] = locate(path);
        return openat(dir, name, new_file, mode);
    }

    std::pair<int, const char*> locate(const std::string& path) {
        auto slash = path.rfind('/');
        if (slash == std::string::npos) return {root_, path.c_str()};
        Bytes parent(path.data(), slash);
        if (parent != path_) {
            path_.clear();
            int dir = root_;
            for (size_t start = 0; start < slash;) {
                auto end = path.find('/', start);
                FD next(openat(dir, path.substr(start, end - start).c_str(), directory_flags));
                if (fd_ >= 0) close(fd_);
                fd_ = std::exchange(next.fd, -1);
                dir = fd_;
                start = end + 1;
            }
            path_ = parent;
        }
        return {fd_, path.c_str() + slash + 1};
    }
};

std::string hex_oid(Bytes raw) {
    check(raw.size() == 20);
    constexpr Bytes digits = "0123456789abcdef";
    std::string result;
    result.reserve(40);
    for (unsigned char c : raw) {
        result += digits[c >> 4];
        result += digits[c & 15];
    }
    return result;
}

std::string folded(Bytes name, bool allow_high_bytes) {
    // Defer Unicode normalization, platform aliases and unusual names to Git.
    check(!name.empty() && name.size() <= 255 && name.back() != '.' && name.back() != ' ');
    std::string result;
    for (unsigned char c : name) {
        check(((c >= 32 && c < 127) || (allow_high_bytes && c >= 128 && name.front() != '.')) &&
              c != '/' && c != '\\' && c != ':');
        result += static_cast<char>((c >= 'A' && c <= 'Z') ? c + 32 : c);
    }
    check(result != ".git" && !result.starts_with("git~"));
    return result;
}

struct Entry {
    std::string path;
    std::string oid; // Raw 20 bytes for the v2 index.
    unsigned mode;
    struct stat info{};
    bool created = false;
    bool attributes = false;
    Entry* repeat = nullptr;
};

struct Directory {
    std::string path;
    std::string id;
    bool created = false;
};

// The reader caps total expansion per call, including reconstructed delta
// bases. An otherwise valid run of large files can exceed that budget. Split
// the batch and consume each half separately, without raising the memory cap.
// A bad single object still fails the checkout and triggers rollback.
template<typename Consume>
void read_batch(const fs::path& git, const std::vector<std::string>& ids, Consume& consume) {
    if (ids.empty()) return;
    std::vector<Decoded> objects;
    try {
        objects = read_objects(git, ids);
    } catch (const std::runtime_error&) {
        if (ids.size() == 1) throw;
        auto middle = ids.begin() + ids.size() / 2;
        read_batch(git, {ids.begin(), middle}, consume);
        read_batch(git, {middle, ids.end()}, consume);
        return;
    }
    for (const auto& obj : objects) consume(obj);
}

// Accept only attributes with no worktree conversions. Macros, encodings,
// filters, line endings and unknown attributes take Git's full path.
void check_attributes(const Decoded& attributes, bool direct = false) {
    check(attributes.type == "blob" && attributes.data.size() <= MiB);
    std::istringstream lines(attributes.data);
    for (std::string line; std::getline(lines, line);) {
        std::istringstream tokens(line);
        std::string pattern;
        if (!(tokens >> pattern) || pattern.starts_with('#')) continue;
        check(!pattern.starts_with("[attr]") && !pattern.starts_with('"'));
        for (std::string token; tokens >> token;) {
            if (direct && token == "-text") continue;
            auto key = token.substr(0, token.find('='));
            if (key.starts_with('-') || key.starts_with('!')) key.erase(0, 1);
            check(key == "diff" || key == "merge" || key == "whitespace" ||
                  key == "export-ignore" || key == "export-subst" || key.starts_with("linguist-"));
        }
    }
}

struct Plan {
    std::vector<Directory> dirs;
    std::vector<Entry> files;
    size_t path_bytes = 0;

    void expand(const fs::path& git, const std::string& prefix, const Decoded& tree, bool ignore_case,
                bool pending) {
        check(tree.type == "tree" && (prefix.empty() || !tree.data.empty()));
        std::unordered_set<std::string> names;
        Bytes data = tree.data;
        while (!data.empty()) {
            auto space = data.find(' ');
            auto nul = data.find('\0');
            check(space < nul && nul < data.size() && data.size() - nul >= 21);
            auto mode = data.substr(0, space);
            auto name = data.substr(space + 1, nul - space - 1);
            auto id = data.substr(nul + 1, 20);
            data.remove_prefix(nul + 21);
            // Linux byte-preserving filesystems can represent non-ASCII
            // regular names. Still delegate dot aliases and case folding.
#if defined(__linux__)
            auto lower = folded(name, pending && !ignore_case);
#else
            auto lower = folded(name, false);
#endif
            check(names.emplace(ignore_case ? lower : std::string(name)).second);
            std::string path = prefix + std::string(name);
            path_bytes += path.size();
            check(path.size() <= 1023 && path_bytes <= 128 * MiB && dirs.size() + files.size() < 1000000);
            if (lower == ".gitattributes") {
                check(mode == "100644" || mode == "100755");
                if (!pending) check_attributes(read_object(git, hex_oid(id)));
            }
            if (lower == ".gitmodules") check(mode == "100644" || mode == "100755");
            if (mode == "40000") {
                check(std::count(path.begin(), path.end(), '/') < 64);
                dirs.push_back({std::move(path), hex_oid(id)});
                continue;
            }
            unsigned bits = mode == "100644" ? regular : mode == "100755" ? executable :
                            mode == "120000" ? symlink_mode : mode == "160000" ? gitlink : 0;
            check(bits != 0);
            files.push_back({std::move(path), std::string(id), bits});
            files.back().attributes = lower == ".gitattributes";
        }
    }

    Plan(const fs::path& git, const std::string& oid, bool ignore_case,
         std::vector<std::string>* wants = nullptr) {
        auto commit = read_object(git, oid);
        check(commit.type == "commit" && commit.data.starts_with("tree ") &&
              commit.data.size() >= 46 && commit.data[45] == '\n');
        dirs.push_back({"", commit.data.substr(5, 40)});
        // Breadth-first batches share mapped pack indexes. When blobs are
        // still in flight the writer must check attributes before publication.
        for (size_t first = 0; first < dirs.size();) {
            auto end = std::min(first + 128, dirs.size());
            std::vector<std::string> ids;
            for (auto i = first; i < end; ++i) ids.push_back(dirs[i].id);
            auto expand_tree = [&](const Decoded& tree) {
                auto prefix = dirs[first++].path;
                if (!prefix.empty()) prefix += '/';
                expand(git, prefix, tree, ignore_case, wants != nullptr);
            };
            read_batch(git, ids, expand_tree);
        }
        if (wants) {
            // Keep the same breadth-first request ordering as the fetcher.
            std::unordered_set<Bytes> seen;
            seen.reserve(files.size());
            for (const auto& entry : files)
                if (entry.mode != gitlink && seen.emplace(entry.oid).second)
                    wants->push_back(hex_oid(entry.oid));
        }
        std::sort(files.begin(), files.end(), [](const Entry& a, const Entry& b) { return a.path < b.path; });
    }

    void rollback(int root) const {
        Parent parent(root);
        auto remove = [&](const std::string& path, bool is_dir) {
            try {
                auto [dir, name] = parent.locate(path);
                unlinkat(dir, name, is_dir ? AT_REMOVEDIR : 0);
            } catch (...) {
                // The caller owns and can discard the entire private stage.
            }
        };
        for (const auto& file : files)
            if (file.created) remove(file.path, file.mode == gitlink);
        for (auto it = dirs.rbegin(); it != dirs.rend(); ++it)
            if (it->created) remove(it->path, true);
    }
};

void write_entry(Parent& parent, Entry& entry, Bytes data, bool direct = false) {
    if (entry.mode == regular || entry.mode == executable) {
        FD file(parent.create(entry.path, entry.mode == executable ? 0777 : 0666, direct));
        entry.created = true;
        write_all(file.fd, data);
        check(fstat(file.fd, &entry.info) == 0);
        file.finish();
        return;
    }
    auto [dir, name] = parent.locate(entry.path);
    if (entry.mode == gitlink) {
        check(mkdirat(dir, name, 0777) == 0);
    } else {
        check(entry.mode == symlink_mode && !data.empty() && data.size() <= 1023 && data.find('\0') == Bytes::npos);
        check(symlinkat(std::string(data).c_str(), dir, name) == 0);
    }
    entry.created = true;
    check(fstatat(dir, name, &entry.info, AT_SYMLINK_NOFOLLOW) == 0);
}

void create_entry(Parent& parent, Entry& entry, const Decoded* blob) {
    check(entry.mode == gitlink || (blob && blob->type == "blob"));
    write_entry(parent, entry, blob ? Bytes(blob->data) : Bytes{});
}

template<typename Task>
void parallel_batches(size_t count, size_t batch, Task task) {
    if (!count) return;
    std::atomic<size_t> next{0};
    std::atomic<bool> failed{false};
    auto worker = [&] {
        try {
            while (!failed.load()) {
                auto first = next.fetch_add(batch);
                if (first >= count) break;
                task(first, std::min(count, first + batch));
            }
        } catch (...) {
            failed.store(true);
        }
    };
    auto threads = std::clamp<size_t>(std::thread::hardware_concurrency(), 1, 6);
    std::vector<std::jthread> workers;
    for (size_t i = 1; i < threads && i * batch < count; ++i) workers.emplace_back(worker);
    worker();
    workers.clear(); // Join before reading stat data or rolling back a failure.
    check(!failed.load());
}

#ifdef __APPLE__
bool on_apfs(int root) {
    struct statfs volume{};
    return !std::getenv("TACHYON_NO_APFS") && fstatfs(root, &volume) == 0 &&
           Bytes(volume.f_fstypename) == "apfs";
}

bool clone_entry(Parent& source, Parent& target, const Entry& original, Entry& copy) {
    auto [from, from_name] = source.locate(original.path);
    auto [to, to_name] = target.locate(copy.path);
    // Both names are single components in already-opened directories. The
    // syscall is atomic and refuses to replace an existing destination.
    if (clonefileat(from, from_name, to, to_name, CLONE_NOFOLLOW | CLONE_NOOWNERCOPY) < 0) {
        check(errno == ENOTSUP || errno == EXDEV || errno == ENOSYS || errno == EINVAL ||
              errno == EACCES || errno == EPERM);
        return false;
    }
    copy.created = true;
    check(fstatat(to, to_name, &copy.info, AT_SYMLINK_NOFOLLOW) == 0);
    check(S_ISREG(copy.info.st_mode) && copy.info.st_mode == original.info.st_mode &&
          copy.info.st_size == original.info.st_size && copy.info.st_ino != original.info.st_ino);
    return true;
}
#endif

void make_directories(int root, Plan& plan) {
    // Plan expands trees in breadth-first order. Siblings can be created
    // concurrently once the preceding level has been joined.
    for (size_t start = 1, depth = 0; start < plan.dirs.size(); ++depth) {
        auto stop = start;
        while (stop < plan.dirs.size()) {
            const auto& path = plan.dirs[stop].path;
            if (static_cast<size_t>(std::count(path.begin(), path.end(), '/')) != depth) break;
            ++stop;
        }
        check(start < stop);
        parallel_batches(stop - start, 32, [&](size_t first, size_t end) {
            Parent parent(root);
            for (auto i = start + first; i < start + end; ++i) {
                auto& folder = plan.dirs[i];
                auto [dir, name] = parent.locate(folder.path);
                check(mkdirat(dir, name, 0777) == 0);
                folder.created = true;
            }
        });
        start = stop;
    }
}

void populate(int root, const fs::path& git, Plan& plan) {
    make_directories(root, plan);
    // Index order is immutable. Use a separate work list and only share
    // content between regular files with the exact same Git mode and OID.
    std::vector<Entry*> writes;
    writes.reserve(plan.files.size());
#ifdef __APPLE__
    std::vector<std::pair<const Entry*, Entry*>> copies;
    const bool apfs = on_apfs(root);
    std::array<std::unordered_map<Bytes, Entry*>, 2> first_by_mode;
#endif
    for (auto& file : plan.files) {
#ifdef __APPLE__
        if (apfs && (file.mode == regular || file.mode == executable)) {
            auto& first = first_by_mode[file.mode == executable];
            auto [it, fresh] = first.emplace(file.oid, &file);
            if (!fresh) {
                copies.emplace_back(it->second, &file);
                continue;
            }
        }
#endif
        writes.push_back(&file);
    }

    std::atomic<size_t> written{0};
    auto account = [&](size_t bytes) {
        check(written.fetch_add(bytes) + bytes <= 8ULL * 1024 * MiB);
    };
    parallel_batches(writes.size(), 96, [&](size_t first, size_t end) {
        Parent local(root);
        std::vector<std::string> ids;
        for (auto i = first; i < end; ++i)
            if (writes[i]->mode != gitlink) ids.push_back(hex_oid(writes[i]->oid));
        auto write_blob = [&](const Decoded& blob) {
            while (first < end && writes[first]->mode == gitlink)
                create_entry(local, *writes[first++], nullptr);
            check(first < end);
            account(blob.data.size());
            create_entry(local, *writes[first++], &blob);
        };
        read_batch(git, ids, write_blob);
        while (first < end) create_entry(local, *writes[first++], nullptr);
    });

#ifdef __APPLE__
    // The join above guarantees that every source was verified and closed.
    // Count logical bytes even when the filesystem shares physical blocks.
    std::atomic<size_t> cloned{0};
    parallel_batches(copies.size(), 32, [&](size_t first, size_t end) {
        Parent source(root), target(root);
        for (auto i = first; i < end; ++i) {
            auto [original, copy] = copies[i];
            account(static_cast<size_t>(original->info.st_size));
            if (clone_entry(source, target, *original, *copy)) {
                ++cloned;
            } else {
                auto blob = read_object(git, hex_oid(copy->oid));
                create_entry(target, *copy, &blob);
            }
        }
    });
    if (cloned && std::getenv("TACHYON_TRACE"))
        std::fprintf(stderr, "tachyon: APFS cloned %zu repeated files\n", cloned.load());
#endif
}

void put32(std::string& bytes, uint32_t n) {
    for (int shift : {24, 16, 8, 0}) bytes += static_cast<char>(n >> shift);
}

std::string encode_index(const Plan& plan) {
    std::string bytes = "DIRC";
    bytes.reserve(32 + plan.files.size() * 72 + plan.path_bytes);
    put32(bytes, 2);
    put32(bytes, static_cast<uint32_t>(plan.files.size()));
    for (const auto& file : plan.files) {
        auto start = bytes.size();
        const auto& st = file.info;
#ifdef __APPLE__
        auto changed = st.st_ctimespec, modified = st.st_mtimespec;
#else
        auto changed = st.st_ctim, modified = st.st_mtim;
#endif
        put32(bytes, static_cast<uint32_t>(changed.tv_sec));
        put32(bytes, static_cast<uint32_t>(changed.tv_nsec));
        put32(bytes, static_cast<uint32_t>(modified.tv_sec));
        put32(bytes, static_cast<uint32_t>(modified.tv_nsec));
        put32(bytes, static_cast<uint32_t>(st.st_dev));
        put32(bytes, static_cast<uint32_t>(st.st_ino));
        put32(bytes, file.mode);
        put32(bytes, static_cast<uint32_t>(st.st_uid));
        put32(bytes, static_cast<uint32_t>(st.st_gid));
        put32(bytes, static_cast<uint32_t>(st.st_size));
        bytes += file.oid;
        bytes += static_cast<char>(file.path.size() >> 8);
        bytes += static_cast<char>(file.path.size());
        bytes += file.path;
        bytes.append(8 - (bytes.size() - start) % 8, '\0');
    }
    std::array<unsigned char, 20> digest;
    check(git_digest(bytes.data(), bytes.size(), digest.data()));
    bytes.append(reinterpret_cast<const char*>(digest.data()), digest.size());
    return bytes;
}

bool absent(int dir, const char* name) {
    struct stat st{};
    return fstatat(dir, name, &st, AT_SYMLINK_NOFOLLOW) == -1 && errno == ENOENT;
}

void publish_index(int git, const Plan& plan, const std::function<bool()>& convert = {}) {
    FD lock(openat(git, "index.lock", new_file, 0666));
    try {
        write_all(lock.fd, encode_index(plan));
        // Git can read the private index while applying attributes. Only
        // fixed-width stat fields change, so the encoded size stays constant.
        if (convert && convert()) {
            check(lseek(lock.fd, 0, SEEK_SET) == 0);
            write_all(lock.fd, encode_index(plan));
        }
        lock.finish();
        check(linkat(git, "index.lock", git, "index", 0) == 0);
    } catch (...) {
        unlinkat(git, "index.lock", 0);
        throw;
    }
    unlinkat(git, "index.lock", 0);
}

void check_stage(const fs::path& worktree, int git) {
    for (const auto& child : fs::directory_iterator(worktree)) check(child.path().filename() == ".git");
    check(absent(git, "index") && absent(git, "index.lock"));
    check(!fs::exists(worktree / ".git/info/attributes"));
}

// Each verified blob is borrowed from the indexer's scratch buffer. No
// uncompressed repository-sized copy is retained. An OID may occur in more
// than one pack, so only one worker can claim its entire list of paths.
class DirectWriter final : public CheckoutWriter {
    struct Targets {
        Entry* first = nullptr;
        std::atomic_flag claimed = ATOMIC_FLAG_INIT;
    };
    FD root_, git_;
    Plan plan_;
    std::unordered_map<Bytes, Targets> targets_;
    std::atomic<size_t> written_{0};
    std::atomic<bool> failed_{false};
    std::atomic<bool> conversions_{false};
    bool committed_ = false;

    bool convert_files(const Git& git) {
        if (std::getenv("TACHYON_TRACE"))
            std::fprintf(stderr, "tachyon: applying Git worktree conversions\n");
        // Ask Git to resolve macros and nested rules. LF alone needs no
        // conversion, but ident, encoding and filters still take precedence.
        const auto files = git({"ls-files", "-z", "--", ".",
            ":(exclude,attr:!eol !filter !working-tree-encoding !ident !crlf !text)",
            ":(exclude,attr:eol=lf !filter !working-tree-encoding !ident !crlf)"});
        Parent parent(root_.fd);
        bool changed = false;
        for (size_t pos = 0; pos < files.size();) {
            std::vector<std::string> args{"checkout-index", "--"};
            std::vector<Entry*> affected;
            for (size_t bytes = 0; pos < files.size() && bytes < 64 * 1024;) {
                auto end = files.find('\0', pos);
                check(end != std::string::npos);
                auto path = Bytes(files).substr(pos, end - pos);
                pos = end + 1;
                auto it = std::lower_bound(plan_.files.begin(), plan_.files.end(), path,
                    [](const Entry& file, Bytes key) { return Bytes(file.path) < key; });
                check(it != plan_.files.end() && it->path == path);
                if (it->mode != regular && it->mode != executable) continue;
                // Remove our own staged copy so Git cannot skip a stat match.
                auto [dir, name] = parent.locate(it->path);
                check(unlinkat(dir, name, 0) == 0);
                args.push_back(it->path);
                affected.push_back(&*it);
                bytes += path.size() + 1;
            }
            if (affected.empty()) continue;
            git(std::move(args));
            for (auto* file : affected) {
                auto [dir, name] = parent.locate(file->path);
                check(fstatat(dir, name, &file->info, AT_SYMLINK_NOFOLLOW) == 0 && S_ISREG(file->info.st_mode));
            }
            changed = true;
        }
        return changed;
    }

public:
    DirectWriter(const fs::path& tree, const std::string& commit, std::vector<std::string>& wants)
        : root_(open(tree.c_str(), directory_flags)), git_(openat(root_.fd, ".git", directory_flags)),
          plan_(tree / ".git", commit, !absent(root_.fd, ".GiT"), &wants) {
        check_stage(tree, git_.fd);
        targets_.reserve(wants.size());
        for (auto& file : plan_.files) {
            if (file.mode == gitlink) continue;
            auto& targets = targets_[file.oid];
            file.repeat = std::exchange(targets.first, &file);
        }
    }

    void prepare() {
        make_directories(root_.fd, plan_);
        Parent parent(root_.fd);
        for (auto& file : plan_.files)
            if (file.mode == gitlink) write_entry(parent, file, {});
    }

    void accept(Bytes oid, Bytes data) noexcept override {
        if (failed_.load(std::memory_order_relaxed)) return;
        try {
            auto it = targets_.find(oid);
            if (it == targets_.end() || it->second.claimed.test_and_set(std::memory_order_relaxed)) return;
            Parent parent(root_.fd);
            for (auto* file = it->second.first; file; file = file->repeat) {
                check(written_.fetch_add(data.size(), std::memory_order_relaxed) + data.size() <= 8192 * MiB);
                if (file->attributes && !conversions_.load(std::memory_order_relaxed)) {
                    check(data.size() <= MiB);
                    try {
                        check_attributes({"blob", std::string(data)}, true);
                    } catch (const Fallback&) {
                        // Keep the stage private. Let Git apply the effective
                        // per-path rules once all nested attributes exist.
                        conversions_.store(true, std::memory_order_relaxed);
                    }
                }
                write_entry(parent, *file, data, true);
            }
        } catch (...) {
            failed_.store(true, std::memory_order_relaxed);
        }
    }

    void cancel() noexcept override { failed_.store(true, std::memory_order_relaxed); }

    bool finish(const Git& git) override {
        if (failed_) return false;
        for (const auto& file : plan_.files) if (!file.created) return false;
        try {
            if (conversions_) publish_index(git_.fd, plan_, [&] { return convert_files(git); });
            else publish_index(git_.fd, plan_);
        } catch (const Fallback&) {
            throw std::runtime_error("cannot publish checkout index");
        }
        committed_ = true;
        if (std::getenv("TACHYON_TRACE"))
            std::fprintf(stderr, "tachyon: fused checkout %zu paths %zu bytes\n", plan_.files.size(), written_.load());
        return true;
    }

    ~DirectWriter() override {
        if (!committed_) plan_.rollback(root_.fd);
    }
};
} // namespace

std::unique_ptr<CheckoutWriter> plan_checkout(const fs::path& tree, const std::string& oid,
                                              std::vector<std::string>& wants) {
    try {
        auto writer = std::make_unique<DirectWriter>(tree, oid, wants);
        writer->prepare();
        return writer;
    } catch (...) {
        wants.clear();
        return nullptr;
    }
}

bool checkout(const fs::path& worktree, const std::string& commit_oid) {
    try {
        FD root(open(worktree.c_str(), directory_flags));
        FD git(openat(root.fd, ".git", directory_flags));
        check_stage(worktree, git.fd);
        Plan plan(worktree / ".git", commit_oid, !absent(root.fd, ".GiT"));
        try {
            populate(root.fd, worktree / ".git", plan);
            publish_index(git.fd, plan);
        } catch (...) {
            plan.rollback(root.fd);
            return false;
        }
        return true;
    } catch (...) {
        return false;
    }
}

} // namespace tachyon
