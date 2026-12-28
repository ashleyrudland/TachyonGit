#include "objects.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <limits>
#include <list>
#include <stdexcept>
#include <string_view>

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>
#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
#else
#include <openssl/sha.h>
#endif

namespace tachyon {
namespace {
namespace fs = std::filesystem;
using Bytes = std::string_view;

constexpr size_t MiB = 1024 * 1024;
constexpr size_t max_object = 64 * MiB;
constexpr size_t oid_size = 20;
constexpr Bytes hex = "0123456789abcdef";
constexpr std::array<Bytes, 5> types{"", "commit", "tree", "blob", "tag"};

struct Unsupported {};
void require(bool ok) {
    if (!ok) throw Unsupported{};
}

Bytes take(Bytes& bytes, size_t count) {
    require(count <= bytes.size());
    auto prefix = bytes.substr(0, count);
    bytes.remove_prefix(count);
    return prefix;
}

unsigned byte(Bytes& bytes) {
    return static_cast<unsigned char>(take(bytes, 1)[0]);
}

uint64_t number(Bytes bytes, size_t pos, size_t length = 4) {
    require(pos <= bytes.size() && length <= bytes.size() - pos);
    uint64_t value = 0;
    for (unsigned char c : bytes.substr(pos, length)) value = (value << 8) | c;
    return value;
}

std::string to_hex(Bytes id) {
    std::string out;
    out.reserve(2 * id.size());
    for (unsigned char c : id) {
        out += hex[c >> 4];
        out += hex[c & 15];
    }
    return out;
}

std::string from_hex(Bytes text) {
    require(text.size() == 2 * oid_size && text.find_first_not_of(hex) == Bytes::npos);
    std::string out;
    for (size_t i = 0; i < text.size(); i += 2)
        out += static_cast<char>(hex.find(text[i]) * 16 + hex.find(text[i + 1]));
    return out;
}

// Git installs immutable packs and indexes by rename. Map them on demand so
// looking up one object does not entail scanning the entire repository.
class Mapping {
    void* addr_;
    size_t size_;

public:
    explicit Mapping(const fs::path& path) {
        int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
        require(fd >= 0);
        struct stat st{};
        if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0) {
            close(fd);
            throw Unsupported{};
        }
        size_ = static_cast<size_t>(st.st_size);
        addr_ = mmap(nullptr, size_, PROT_READ, MAP_PRIVATE, fd, 0);
        close(fd);
        require(addr_ != MAP_FAILED);
    }
    ~Mapping() { munmap(addr_, size_); }
    Mapping(const Mapping&) = delete;
    Mapping& operator=(const Mapping&) = delete;
    Bytes view() const { return {static_cast<const char*>(addr_), size_}; }
};

std::string metadata(const fs::path& path, size_t limit = 4096) {
    Mapping data(path);
    require(data.view().size() <= limit);
    return std::string(data.view());
}

std::string inflate_data(Bytes input, size_t& budget, size_t limit) {
    z_stream z{};
    z.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(input.data()));
    z.avail_in = static_cast<uInt>(std::min<size_t>(input.size(), std::numeric_limits<uInt>::max()));
    require(inflateInit(&z) == Z_OK);
    struct End {
        z_stream* stream;
        ~End() { inflateEnd(stream); }
    } end{&z};

    std::string result;
    std::array<unsigned char, 32768> block;
    int status;
    do {
        z.next_out = block.data();
        z.avail_out = block.size();
        status = inflate(&z, Z_NO_FLUSH);
        require(status == Z_OK || status == Z_STREAM_END);
        size_t n = block.size() - z.avail_out;
        require(n <= budget && n <= limit - result.size());
        budget -= n;
        result.append(reinterpret_cast<const char*>(block.data()), n);
    } while (status != Z_STREAM_END);
    return result;
}

struct Object {
    Bytes kind; // Always one of the string literals in types.
    std::string body;

    void verify(Bytes oid) const {
        auto encoded = std::string(kind) + " " + std::to_string(body.size()) + '\0' + body;
        std::array<unsigned char, oid_size> digest;
#ifdef __APPLE__
        CC_SHA1(encoded.data(), static_cast<CC_LONG>(encoded.size()), digest.data());
#else
        SHA1(reinterpret_cast<const unsigned char*>(encoded.data()), encoded.size(), digest.data());
#endif
        require(oid == Bytes(reinterpret_cast<const char*>(digest.data()), digest.size()));
    }
};

// The size varints in a delta are little-endian groups of seven bits. The
// earlier pack entry header contributes the low four bits for its own size.
size_t read_size(Bytes& in, size_t value = 0, unsigned shift = 0) {
    for (;;) {
        require(shift <= 28);
        auto b = byte(in);
        value |= size_t(b & 127) << shift;
        require(value <= max_object);
        if (!(b & 128)) return value;
        shift += 7;
    }
}

std::string apply_delta(Bytes base, Bytes delta, size_t& budget) {
    require(read_size(delta) == base.size());
    size_t size = read_size(delta);
    require(size <= budget);
    budget -= size;
    std::string result;
    result.reserve(size);
    while (!delta.empty()) {
        unsigned op = byte(delta);
        require(op != 0);
        if (!(op & 128)) {
            require(op <= size - result.size());
            result += take(delta, op);
            continue;
        }

        // Presence bits select up to four offset bytes and three length
        // bytes. A zero copy length is the special encoding for 64 KiB.
        size_t offset = 0, length = 0;
        for (unsigned i = 0; i < 4; ++i)
            if (op & (1u << i)) offset |= size_t(byte(delta)) << (8 * i);
        for (unsigned i = 0; i < 3; ++i)
            if (op & (16u << i)) length |= size_t(byte(delta)) << (8 * i);
        if (!length) length = 65536;
        require(offset <= base.size() && length <= base.size() - offset);
        require(length <= size - result.size());
        result += base.substr(offset, length);
    }
    require(result.size() == size);
    return result;
}

class Pack {
    Mapping idx_;
    fs::path path_;
    std::optional<Mapping> pack_;
    size_t count_;
    static constexpr size_t names = 8 + 256 * 4;

public:
    explicit Pack(fs::path path) : idx_(path), path_(path.replace_extension(".pack")) {
        Bytes idx = idx_.view();
        require(number(idx, 0) == 0xff744f63 && number(idx, 4) == 2);
        count_ = number(idx, names - 4);
        require(idx.size() >= names + 28 * count_ + 40);
    }

    std::optional<size_t> find(Bytes oid) const {
        Bytes idx = idx_.view();
        auto first = static_cast<unsigned char>(oid[0]);
        size_t lo = first ? number(idx, 8 + 4 * (first - 1)) : 0;
        size_t hi = number(idx, 8 + 4 * first);
        require(lo <= hi && hi <= count_);
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            int cmp = idx.substr(names + oid_size * mid, oid_size).compare(oid);
            if (cmp < 0) lo = mid + 1;
            else if (cmp > 0) hi = mid;
            else {
                size_t offset = number(idx, names + 24 * count_ + 4 * mid);
                if (offset & 0x80000000U) {
                    size_t large = names + 28 * count_ + 8 * (offset & 0x7fffffffU);
                    require(large + 8 <= idx.size() - 40);
                    offset = number(idx, large, 8);
                }
                return offset;
            }
        }
        return std::nullopt;
    }

    Bytes data() {
        if (!pack_) {
            auto p = pack_.emplace(path_).view();
            auto idx = idx_.view();
            require(p.size() >= 32 && p.starts_with("PACK"));
            require(number(p, 4) == 2 || number(p, 4) == 3);
            require(number(p, 8) == count_ && p.substr(p.size() - 20) == idx.substr(idx.size() - 40, 20));
        }
        auto p = pack_->view();
        return p.substr(0, p.size() - oid_size);
    }
};

class Store {
    std::list<Pack> packs_;
    size_t budget_ = 256 * MiB;
    size_t remaining_ = 250000;
    fs::path objects_;

    Object packed(Pack& pack, size_t pos, unsigned depth) {
        require(depth < 96 && pos >= 12 && pos < pack.data().size());
        Bytes in = pack.data().substr(pos);
        unsigned b = byte(in), type = (b >> 4) & 7;
        size_t length = b & 15;
        if (b & 128) length = read_size(in, length, 4);

        Object obj;
        if (type == 6) {
            // OFS_DELTA uses a biased, big-endian backward distance.
            unsigned c = byte(in);
            size_t distance = c & 127;
            while (c & 128) {
                require(distance < (pos >> 7));
                c = byte(in);
                distance = ((distance + 1) << 7) | (c & 127);
            }
            require(distance > 0 && distance <= pos);
            obj = packed(pack, pos - distance, depth + 1);
        } else if (type == 7) {
            obj = read(take(in, oid_size), depth + 1);
        } else {
            require(type >= 1 && type <= 4);
            obj.kind = types[type];
        }
        auto body = inflate_data(in, budget_, length);
        require(body.size() == length);
        obj.body = type >= 6 ? apply_delta(obj.body, body, budget_) : std::move(body);
        return obj;
    }

    Object loose(const fs::path& path) {
        auto body = inflate_data(Mapping(path).view(), budget_, max_object);
        auto end = body.find('\0');
        require(end != std::string::npos && end <= 32);
        auto header = body.substr(0, end);
        body.erase(0, end + 1);
        for (auto kind : types)
            if (!kind.empty() && header == std::string(kind) + " " + std::to_string(body.size()))
                return {kind, std::move(body)};
        throw Unsupported{};
    }

public:
    explicit Store(const fs::path& git_dir) : objects_(git_dir / "objects") {
        require(fs::is_directory(objects_));
        if (fs::exists(objects_ / "pack")) {
            for (const auto& file : fs::directory_iterator(objects_ / "pack")) {
                if (file.path().extension() == ".idx") {
                    require(packs_.size() < 128);
                    packs_.emplace_back(file.path());
                }
            }
        }
    }

    Object read(Bytes oid, unsigned depth = 0) {
        require(oid.size() == oid_size && depth < 96 && remaining_ > 0);
        --remaining_;
        for (auto& pack : packs_) {
            if (auto pos = pack.find(oid)) {
                auto obj = packed(pack, *pos, depth);
                obj.verify(oid);
                return obj;
            }
        }
        auto hash = to_hex(oid);
        auto obj = loose(objects_ / hash.substr(0, 2) / hash.substr(2));
        obj.verify(oid);
        return obj;
    }
};

struct Repository {
    std::string packed_refs_;
    Repository() {
        // Keep native reads local to ordinary files-backend worktree roots.
        for (auto key : {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
                         "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_REPLACE_REF_BASE", "GIT_NAMESPACE",
                         "GIT_CONFIG_PARAMETERS", "GIT_TRACE", "GIT_TRACE2", "GIT_TRACE2_EVENT",
                         "GIT_TRACE2_PERF", "GIT_TRACE_PERFORMANCE", "GIT_TRACE_PACK_ACCESS"})
            require(!std::getenv(key));
        if (auto count = std::getenv("GIT_CONFIG_COUNT")) {
            Bytes text(count);
            unsigned limit = 0;
            auto end = text.data() + text.size();
            auto parsed = std::from_chars(text.data(), end, limit);
            require(parsed.ec == std::errc{} && parsed.ptr == end && limit <= 256);
            for (unsigned i = 0; i < limit; ++i) {
                auto key = std::getenv(("GIT_CONFIG_KEY_" + std::to_string(i)).c_str());
                require(key && (Bytes(key).starts_with("http.") || Bytes(key).starts_with("credential.")));
                require(std::getenv(("GIT_CONFIG_VALUE_" + std::to_string(i)).c_str()) != nullptr);
            }
        }
        for (auto path : {".", ".git", ".git/objects", ".git/refs"}) {
            struct stat st{};
            require(lstat(path, &st) == 0 && S_ISDIR(st.st_mode) && st.st_uid == geteuid());
        }
        require(fs::is_regular_file(".git/HEAD") && fs::is_regular_file(".git/config"));
        require(!fs::exists(".git/refs/replace") && !fs::exists(".git/objects/info/alternates"));
        if (fs::exists(".git/packed-refs")) {
            packed_refs_ = metadata(".git/packed-refs", 16 * MiB);
            require(packed_refs_.find(" refs/replace/") == std::string::npos);
        }
    }

    std::string head() const {
        std::string value = metadata(".git/HEAD");
        if (value.ends_with('\n')) value.pop_back();
        if (value.starts_with("ref: refs/heads/")) {
            auto ref = value.substr(5);
            require(ref.find("..") == std::string::npos && ref.find("//") == std::string::npos &&
                    ref.find_first_of("\r\n\\ \t\0", 0, 6) == std::string::npos);
            auto path = fs::path(".git") / ref;
            if (fs::exists(path)) {
                value = metadata(path);
                if (value.ends_with('\n')) value.pop_back();
            } else {
                auto pos = packed_refs_.find(" " + ref + "\n");
                require(pos != std::string::npos && pos >= 40 && (pos == 40 || packed_refs_[pos - 41] == '\n'));
                value = packed_refs_.substr(pos - 40, 40);
            }
        }
        return from_hex(value);
    }
};

std::string tree_id(const Object& commit) {
    require(commit.kind == "commit" && commit.body.starts_with("tree ") &&
            commit.body.size() >= 46 && commit.body[45] == '\n');
    return from_hex(Bytes(commit.body).substr(5, 40));
}

struct Listing {
    Store& store;
    bool recursive, names_only;
    std::string output;

    void append(const Object& obj, const std::string& prefix, unsigned depth = 0) {
        require(depth < 128 && obj.kind == "tree");
        Bytes tree = obj.body;
        while (!tree.empty()) {
            auto mode = take(tree, tree.find(' '));
            take(tree, 1);
            auto name = take(tree, tree.find('\0'));
            take(tree, 1);
            auto oid = take(tree, oid_size);
            require(!name.empty() && name.size() <= 4096 && name.find('/') == Bytes::npos);
            // Let Git apply configured path quoting when a name needs escaping.
            for (unsigned char c : name)
                require(c >= 32 && c < 127 && c != '"' && c != '\\');
            auto path = prefix + std::string(name);
            require(path.size() <= 16384);
            if (mode == "40000" && recursive) {
                append(store.read(oid), path + '/', depth + 1);
                continue;
            }
            require(mode == "40000" || mode == "100644" || mode == "100755" ||
                    mode == "120000" || mode == "160000");
            if (!names_only) {
                if (mode == "40000") output += '0';
                output += mode;
                output += mode == "40000" ? " tree " : mode == "160000" ? " commit " : " blob ";
                output += to_hex(oid);
                output += '\t';
            }
            output += path;
            output += '\n';
            require(output.size() <= max_object);
        }
    }
};

std::string run(const std::vector<std::string>& args) {
    require(args.size() >= 2);
    const auto& command = args.front();
    const auto& target = args.back();
    bool recursive = false, names_only = false;
    if (command == "rev-parse") {
        require(args.size() == 2 && target == "HEAD");
        return to_hex(Repository().head()) + "\n";
    }
    if (command == "ls-tree") {
        for (size_t i = 1; i + 1 < args.size(); ++i) {
            if (args[i] == "-r") recursive = true;
            else if (args[i] == "--name-only") names_only = true;
            else throw Unsupported{};
        }
    } else {
        require(command == "cat-file" && args.size() == 3 &&
                (args[1] == "-t" || args[1] == "-s" || args[1] == "-p"));
    }

    Repository repo;
    Store store(".git");
    auto oid = target == "HEAD" || target == "HEAD^{tree}" ? repo.head() : from_hex(target);
    auto obj = store.read(oid);
    if (target == "HEAD^{tree}" || (command == "ls-tree" && obj.kind == "commit"))
        obj = store.read(tree_id(obj));
    if (command == "cat-file") {
        if (args[1] == "-t") return std::string(obj.kind) + "\n";
        if (args[1] == "-s") return std::to_string(obj.body.size()) + "\n";
        if (obj.kind != "tree") return std::move(obj.body);
    }
    Listing listing{store, recursive, names_only, {}};
    listing.append(obj, {});
    return std::move(listing.output);
}
} // namespace

std::vector<Decoded> read_objects(const fs::path& git_dir, const std::vector<std::string>& oids) {
    try {
        Store store(git_dir);
        std::vector<Decoded> out;
        out.reserve(oids.size());
        for (const auto& oid : oids) {
            auto obj = store.read(from_hex(oid));
            out.push_back({std::string(obj.kind), std::move(obj.body)});
        }
        return out;
    } catch (const Unsupported&) {
        throw std::runtime_error("missing, corrupt, or unsupported Git object");
    }
}

Decoded read_object(const fs::path& git_dir, const std::string& oid) {
    auto objects = read_objects(git_dir, {oid});
    return std::move(objects.front());
}

std::optional<int> try_read_command(const std::vector<std::string>& args) {
    if (args.empty() || (args[0] != "cat-file" && args[0] != "rev-parse" && args[0] != "ls-tree"))
        return std::nullopt;
    try {
        const auto output = run(args);
        // Commit stdout only after decoding and verifying the complete result.
        return std::fwrite(output.data(), 1, output.size(), stdout) == output.size() &&
                       std::fflush(stdout) == 0 ? 0 : 1;
    } catch (const Unsupported&) {
    } catch (const std::exception&) {
    }
    return std::nullopt;
}

} // namespace tachyon
