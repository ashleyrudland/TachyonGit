#include "fast_index.hpp"
#include <cstddef>
#include "../third_party/sha1dc/sha1.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <future>
#include <memory>
#include <new>
#include <mutex>
#ifdef __APPLE__
#include <semaphore>
#endif
#include <span>
#include <string_view>
#include <thread>
#include <vector>

#include <arpa/inet.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>
#include "digest.hpp"

namespace tachyon {
namespace {
namespace fs = std::filesystem;
using Byte = unsigned char;
using Bytes = std::span<const Byte>;
using Digest = std::array<Byte, 20>;

constexpr size_t MiB = 1024 * 1024;
constexpr size_t max_object = 64 * MiB;
constexpr size_t max_entries = 2'000'000;
constexpr uint32_t none = UINT32_MAX;

struct Unsupported {};
void require(bool ok) {
    if (!ok) throw Unsupported{};
}

class Mapping {
    void* data_;
    size_t size_;

public:
    explicit Mapping(const fs::path& pack) {
        int fd = open(pack.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
        require(fd >= 0);
        struct stat st{};
        // Keep every offset representable directly in an index v2 offset slot.
        if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 32 || st.st_size > INT32_MAX) {
            close(fd);
            throw Unsupported{};
        }
        size_ = static_cast<size_t>(st.st_size);
        data_ = mmap(nullptr, size_, PROT_READ, MAP_PRIVATE, fd, 0);
        close(fd);
        require(data_ != MAP_FAILED);
    }
    ~Mapping() { munmap(data_, size_); }
    Mapping(const Mapping&) = delete;
    Mapping& operator=(const Mapping&) = delete;
    Bytes bytes() const { return {static_cast<const Byte*>(data_), size_}; }
};

Digest digest(Bytes data) {
    Digest result;
    require(git_digest(data.data(), data.size(), result.data()));
    return result;
}

// Reserve space before the body for the canonical Git header. Hashing then
// needs one contiguous span, without allocating or copying the object again.
class Buffer {
    static constexpr size_t prefix = 32;
    std::unique_ptr<Byte[]> storage_;
    size_t capacity_ = 0;

public:
    Byte* reserve(size_t length) {
        require(length <= max_object);
        if (!storage_ || length > capacity_) {
            storage_ = std::make_unique_for_overwrite<Byte[]>(prefix + length + 1);
            capacity_ = length;
        }
        return storage_.get() + prefix;
    }

    Digest id(unsigned type, size_t length) {
        constexpr std::array<std::string_view, 5> names{"", "commit ", "tree ", "blob ", "tag "};
        auto name = names[type];
        char digits[16];
        const auto n = std::to_chars(digits, digits + sizeof digits, length).ptr - digits;
        auto* body = storage_.get() + prefix;
        auto* start = body - n - 1 - name.size();
        std::memcpy(start, name.data(), name.size());
        std::memcpy(body - n - 1, digits, n);
        body[-1] = 0;
        // Verify incoming object names with the collision-detecting library
        // used by Git. The ordinary platform digest above is only for file
        // trailers. A rejected pack is handed back to Git for validation.
        SHA1_CTX ctx;
        SHA1DCInit(&ctx);
        SHA1DCUpdate(&ctx, reinterpret_cast<const char*>(start), (body - start) + length);
        Digest value;
        require(SHA1DCFinal(value.data(), &ctx) == 0);
        return value;
    }
};

class Inflater {
    z_stream stream_{};

public:
    Inflater() { require(inflateInit(&stream_) == Z_OK); }
    ~Inflater() { inflateEnd(&stream_); }
    Inflater(const Inflater&) = delete;
    Inflater& operator=(const Inflater&) = delete;

    size_t read(Bytes input, Byte* out, size_t capacity) {
        require(inflateReset(&stream_) == Z_OK);
        stream_.next_in = const_cast<Byte*>(input.data());
        stream_.avail_in = static_cast<uInt>(input.size());
        stream_.next_out = out;
        stream_.avail_out = static_cast<uInt>(capacity);
        if (inflate(&stream_, Z_FINISH) != Z_STREAM_END) return 0;
        return stream_.total_in;
    }

    // A zlib stream can span any number of sideband packets. Keep the
    // inflater and output buffer until the exact end of this object.
    template<class Reader>
    void unpack_next(Reader& reader, Byte* out, size_t expected) {
        require(inflateReset(&stream_) == Z_OK);
        stream_.next_out = out;
        stream_.avail_out = static_cast<uInt>(expected + 1);
        for (;;) {
            auto input = reader.peek(1);
            stream_.next_in = const_cast<Byte*>(input.data());
            stream_.avail_in = static_cast<uInt>(input.size());
            auto status = inflate(&stream_, Z_NO_FLUSH);
            auto used = input.size() - stream_.avail_in;
            reader.consume(used);
            if (status == Z_STREAM_END) break;
            require(status == Z_OK && used > 0 && stream_.avail_out);
        }
        require(stream_.total_out == expected);
    }

    size_t unpack(Bytes input, Byte* out, size_t expected) {
        auto consumed = read(input, out, expected + 1);
        require(consumed && stream_.total_out == expected);
        return consumed;
    }
};

// One slot per distinct object, regardless of how many historical trees refer
// to it. The type is either required by an edge, or both required and present.
// No entry is ever removed, so readers can inspect a published ID without a
// mutex. Only the worker claiming an empty slot ever writes its ID.
struct Closure {
    static constexpr unsigned present = 8, writing = 16;
    static constexpr size_t capacity = 1 << 22;
    struct Slot {
        std::atomic_uint flags{0};
        Digest id;
    };
    // Small packs should not have to initialize and walk a 96 MiB table.
    // A given ID always probes its primary slots in the same order. Only a
    // long collision chain needs the shared overflow table. Slots never move.
    static constexpr size_t primary = 1 << 17;
    static constexpr size_t local_probes = 12;
    static_assert(sizeof(Slot) * (primary + capacity) <= 128 * MiB);
    std::once_flag init, grow;
    std::unique_ptr<Slot[]> slots, overflow;
    size_t size = 0;

    // The first pack fixes the layout for every concurrent indexer. A large
    // pack goes straight to the original full-size table, with no extra probes.
    void prepare(size_t count) {
        std::call_once(init, [&] {
            size = count > primary / 8 ? capacity : primary;
            slots = std::make_unique<Slot[]>(size);
        });
    }

    std::atomic_bool valid{true};
    std::atomic_uint active{0};

    static uint32_t hash(const Byte* id) {
        uint32_t n;
        std::memcpy(&n, id, sizeof n);
        return n;
    }

    bool insert(Slot* table, size_t count, size_t probes, const Byte* id, unsigned type, bool object) {
        auto start = hash(id);
        for (size_t probe = 0; probe < probes; ++probe) {
            auto& slot = table[(start + probe) & (count - 1)];
            unsigned flags = slot.flags.load(std::memory_order_acquire);
            if (!flags && slot.flags.compare_exchange_strong(flags, writing, std::memory_order_acquire)) {
                std::memcpy(slot.id.data(), id, slot.id.size());
                slot.flags.store(type | (object ? present : 0), std::memory_order_release);
                return true;
            }
            while (flags == writing) {
                std::this_thread::yield();
                flags = slot.flags.load(std::memory_order_acquire);
            }
            if (std::memcmp(slot.id.data(), id, slot.id.size())) continue;
            require((flags & ~present) == type);
            if (object && !(flags & present)) slot.flags.fetch_or(present, std::memory_order_relaxed);
            return true;
        }
        return false;
    }

    void record(const Byte* id, unsigned type, bool object) {
        if (insert(slots.get(), size, size == primary ? local_probes : 64, id, type, object)) return;
        require(size == primary);
        std::call_once(grow, [&] { overflow = std::make_unique<Slot[]>(capacity); });
        require(insert(overflow.get(), capacity, 64, id, type, object));
    }
};

// Commit and tag headers carry hex IDs. Tree entries carry raw 20-byte IDs.
Digest parse_id(std::string_view hex) {
    require(hex.size() == 40);
    auto digit = [](char c) -> unsigned {
        if (c >= '0' && c <= '9') return c - '0';
        require(c >= 'a' && c <= 'f');
        return c - 'a' + 10;
    };
    Digest id;
    for (size_t i = 0; i < id.size(); ++i)
        id[i] = static_cast<Byte>(digit(hex[i * 2]) * 16 + digit(hex[i * 2 + 1]));
    return id;
}

struct GraphWriter {
    Closure* graph;
    BlobSink* sink;
    // Most entries remain identical between adjacent versions of a tree.
    // Keep a small direct-mapped cache per indexing worker for these edges.
    struct Recent {
        Digest id;
        unsigned type = 0;
    };
    static constexpr size_t cache_size = 4096;
    std::unique_ptr<Recent[]> cache;

    void edge(const Byte* id, unsigned type) {
        if (!cache) cache = std::make_unique<Recent[]>(cache_size);
        auto& last = cache[Closure::hash(id) & (cache_size - 1)];
        if (last.type == type && !std::memcmp(last.id.data(), id, last.id.size())) return;
        graph->record(id, type, false);
        last.type = type;
        std::memcpy(last.id.data(), id, last.id.size());
    }

    void tree(std::string_view data) {
        while (!data.empty()) {
            auto space = data.find(' ');
            require(space == 5 || space == 6);
            auto mode = data.substr(0, space);
            auto nul = data.find('\0', space + 1);
            require(nul != data.npos && nul > space + 1 && data.size() - nul >= 21);
            auto name = data.substr(space + 1, nul - space - 1);
            require(name != "." && name != ".." && !name.contains('/'));
            auto* id = reinterpret_cast<const Byte*>(data.data() + nul + 1);
            if (mode == "40000") edge(id, 2);
            else if (mode != "160000") {
                // Old Git versions also emitted non-canonical regular-file permissions.
                require(mode == "120000" || (mode.size() == 6 && mode.starts_with("100") &&
                        mode.substr(3).find_first_not_of("01234567") == mode.npos));
                edge(id, 3);
            }
            data.remove_prefix(nul + 21);
        }
    }

    void headers(unsigned type, std::string_view data) {
        auto line = [&] {
            auto lf = data.find('\n');
            require(lf != data.npos && lf <= MiB);
            auto text = data.substr(0, lf);
            require(!text.contains('\0') && !text.contains('\r'));
            data.remove_prefix(lf + 1);
            return text;
        };
        auto field = [&](std::string_view key) {
            auto text = line();
            require(text.starts_with(key) && text.size() > key.size());
            return text.substr(key.size());
        };
        if (type == 1) {
            edge(parse_id(field("tree ")).data(), 2);
            while (data.starts_with("parent ")) edge(parse_id(field("parent ")).data(), 1);
            field("author ");
            field("committer ");
        } else {
            auto target = parse_id(field("object "));
            auto kind = field("type ");
            unsigned expected = kind == "commit" ? 1 : kind == "tree" ? 2 :
                                kind == "blob" ? 3 : kind == "tag" ? 4 : 0;
            require(expected != 0);
            edge(target.data(), expected);
            field("tag ");
            if (data.starts_with("tagger ")) field("tagger ");
        }
        // Ignore only known, non-connectivity metadata and its continuations.
        while (!data.starts_with('\n')) {
            auto text = line();
            require(type == 1 && (text.starts_with("encoding ") || text.starts_with("gpgsig ") ||
                    text.starts_with("gpgsig-sha256 ") || text.starts_with("mergetag ") ||
                    text.starts_with("change-id ")));
            while (data.starts_with(' ')) line();
        }
    }

    void object(const Digest& id, unsigned type, const Byte* data, size_t length) noexcept {
        std::string_view body(reinterpret_cast<const char*>(data), length);
        if (sink && type == 3) {
#ifdef __APPLE__
            // Bound APFS directory contention in both packet and whole-pack
            // scans. Never hold a writer slot while waiting for network data.
            static std::counting_semaphore<4> writers(4);
            writers.acquire();
#endif
            sink->accept({reinterpret_cast<const char*>(id.data()), id.size()}, body);
#ifdef __APPLE__
            writers.release();
#endif
        }
        if (!graph || !graph->valid.load(std::memory_order_relaxed)) return;
        try {
            graph->record(id.data(), type, true);
            if (type == 3) return;
            if (type == 2) tree(body);
            else headers(type, body);
        } catch (...) {
            // Parsing for connectivity is optional. A Git-readable pack can
            // still be installed and traversed by Git for unusual formats.
            graph->valid.store(false, std::memory_order_relaxed);
        }
    }
};

template<class Task>
void parallel(size_t count, size_t workers, Task task, Closure* graph = nullptr, BlobSink* sink = nullptr) {
    if (!count) return;
    std::atomic_size_t next = 0;
    auto run = [&] {
        try {
            Inflater z;
            Buffer scratch;
            GraphWriter writer{graph, sink, {}};
            for (;;) {
                const size_t i = next.fetch_add(1, std::memory_order_relaxed);
                if (i >= count) return;
                task(i, z, scratch, writer);
            }
        } catch (...) {
            next.store(count, std::memory_order_relaxed);
            throw;
        }
    };
    std::vector<std::future<void>> pending;
    for (size_t i = 1; i < std::min(count, workers); ++i)
        pending.push_back(std::async(std::launch::async, run));
    run();
    for (auto& job : pending) job.get();
}

// A pack has no entry directory yet. Probe for a complete zlib stream near
// each partition and use its *end* as a tentative split. Every byte must then
// parse as part of an entry, from offset 12 through to the exact pack trailer.
// A false positive inside a binary blob fails that check and falls back to Git.
size_t split(Bytes pack, size_t start, Inflater& z, Buffer& scratch) {
    // Large source blobs can expand well beyond 128 KiB. Probe enough output
    // to avoid collapsing adjacent stripes into one serial scan.
    auto* out = scratch.reserve(2 * MiB);
    size_t limit = std::min(pack.size(), start + MiB / 2);
    unsigned candidates = 0;
    for (size_t pos = start; pos + 1 < limit && candidates < 256; ++pos) {
        if (pack[pos] != 0x78 || (0x7800u + pack[pos + 1]) % 31 != 0) continue;
        ++candidates;
        auto input = pack.subspan(pos, std::min(pack.size() - pos, size_t(256 * 1024)));
        if (auto n = z.read(input, out, 2 * MiB)) return pos + n;
    }
    return pack.size();
}

unsigned pop(Bytes& data) {
    require(!data.empty());
    unsigned n = data.front();
    data = data.subspan(1);
    return n;
}

size_t read_size(Bytes& data, size_t n = 0, unsigned shift = 0) {
    for (;;) {
        require(shift < 32);
        auto b = pop(data);
        n |= size_t(b & 127) << shift;
        require(n <= max_object);
        if (!(b & 128)) return n;
        shift += 7;
    }
}

struct Entry {
    Digest id{};
    uint32_t offset, data, size, crc;
    uint32_t base = none, child = none, sibling = none;
    unsigned type;
};

struct Budget {
    std::atomic_size_t entries = 0;
    std::atomic_size_t inflated = 0;
    std::atomic_size_t resolved = 0;

    // DFS retains just the current ancestry, never every expanded object.
    std::atomic_size_t active = 0;
};

Entry entry_header(Bytes& in, uint32_t offset, Budget& budget) {
    require(budget.entries.fetch_add(1, std::memory_order_relaxed) < max_entries);
    Entry entry{};
    entry.offset = offset;
    size_t initial = in.size();
    auto b = pop(in);
    entry.type = (b >> 4) & 7;
    entry.size = static_cast<uint32_t>((b & 128) ? read_size(in, b & 15, 4) : b & 15);
    if (entry.type == 6) {
        unsigned c = pop(in);
        size_t distance = c & 127;
        while (c & 128) {
            require(distance < (entry.offset >> 7));
            c = pop(in);
            distance = ((distance + 1) << 7) | (c & 127);
        }
        require(distance && distance <= entry.offset - 12);
        entry.base = static_cast<uint32_t>(entry.offset - distance);
    } else {
        require(entry.type >= 1 && entry.type <= 4); // Includes REF_DELTA in fallback.
    }
    entry.data = static_cast<uint32_t>(offset + initial - in.size());
    require(budget.inflated.fetch_add(entry.size, std::memory_order_relaxed) + entry.size <= 8192 * MiB);
    return entry;
}

std::vector<Entry> scan(Bytes pack, size_t from, size_t to, Inflater& z, Buffer& scratch,
                        Budget& budget, GraphWriter& writer) {
    std::vector<Entry> result;
    auto in = pack.subspan(from, to - from);
    while (!in.empty()) {
        auto start = in;
        auto entry = entry_header(in, static_cast<uint32_t>(to - in.size()), budget);
        auto* data = scratch.reserve(entry.size);
        size_t n = z.unpack(in, data, entry.size);
        in = in.subspan(n);
        entry.crc = static_cast<uint32_t>(crc32(0, start.data(), static_cast<uInt>(start.size() - in.size())));
        if (entry.type != 6) {
            entry.id = scratch.id(entry.type, entry.size);
            writer.object(entry.id, entry.type, data, entry.size);
        }
        result.push_back(entry);
    }
    return result;
}

void patch(Bytes delta, Bytes base, std::span<Byte> out) {
    while (!delta.empty()) {
        auto op = pop(delta);
        if (op & 128) {
            size_t offset = 0, length = 0;
            for (unsigned i = 0; i < 4; ++i)
                if (op & (1u << i)) offset |= size_t(pop(delta)) << (8 * i);
            for (unsigned i = 0; i < 3; ++i)
                if (op & (16u << i)) length |= size_t(pop(delta)) << (8 * i);
            if (!length) length = 65536;
            require(offset <= base.size() && length <= base.size() - offset && length <= out.size());
            std::memcpy(out.data(), base.data() + offset, length);
            out = out.subspan(length);
        } else {
            require(op && op <= out.size() && op <= delta.size());
            std::memcpy(out.data(), delta.data(), op);
            out = out.subspan(op);
            delta = delta.subspan(op);
        }
    }
    require(out.empty());
}

struct Resolver {
    Bytes pack;
    std::vector<Entry>& entries;
    Budget& budget;
    Inflater& z;
    Buffer& scratch;
    GraphWriter& writer;

    void visit(const Entry& parent, Bytes base, unsigned type, size_t depth = 0) {
        require(depth < 128);
        for (auto i = parent.child; i != none; i = entries[i].sibling) {
            auto& child = entries[i];
            auto* instructions = scratch.reserve(child.size);
            z.unpack(pack.subspan(child.data), instructions, child.size);
            Bytes delta(instructions, child.size);
            require(read_size(delta) == base.size());
            auto size = read_size(delta);
            require(budget.resolved.fetch_add(size, std::memory_order_relaxed) + size <= 32768 * MiB);
            require(budget.active.fetch_add(size, std::memory_order_relaxed) + size <= 512 * MiB);
            Buffer buf;
            auto* result = buf.reserve(size);
            patch(delta, base, {result, size});
            child.id = buf.id(type, size);
            writer.object(child.id, type, result, size);
            if (child.child != none) visit(child, {result, size}, type, depth + 1);
            budget.active.fetch_sub(size, std::memory_order_relaxed);
        }
    }
};

void resolve(Bytes pack, std::vector<Entry>& entries, size_t workers, Budget& budget,
             Closure* graph, BlobSink* sink) {
    std::vector<size_t> roots;
    for (size_t i = 0; i < entries.size(); ++i) {
        auto& entry = entries[i];
        if (entry.base == none) continue;
        auto last = entries.begin() + i;
        auto base = std::lower_bound(entries.begin(), last, entry.base,
                                     [](const Entry& e, uint32_t offset) { return e.offset < offset; });
        require(base != last && base->offset == entry.base);
        if (base->child == none && base->base == none) roots.push_back(base - entries.begin());
        entry.sibling = base->child;
        base->child = static_cast<uint32_t>(i);
    }
    // Start costly families first so a large base cannot strand the last worker.
    std::sort(roots.begin(), roots.end(), [&](size_t a, size_t b) {
        return entries[a].size > entries[b].size;
    });
    // Re-inflate only non-deltas used as bases. Independent families have no
    // shared writes, and the delta instruction scratch space is thread-local.
    parallel(roots.size(), workers, [&](size_t i, Inflater& z, Buffer& scratch, GraphWriter& writer) {
        auto& root = entries[roots[i]];
        Buffer base;
        auto* out = base.reserve(root.size);
        z.unpack(pack.subspan(root.data), out, root.size);
        Resolver{pack, entries, budget, z, scratch, writer}.visit(root, {out, root.size}, root.type);
    }, graph, sink);
}

std::vector<Byte> build_index(std::vector<Entry>& entries, const Digest& checksum) {
    std::sort(entries.begin(), entries.end(), [](const Entry& a, const Entry& b) { return a.id < b.id; });
    std::array<uint32_t, 256> fanout{};
    for (size_t i = 0; i < entries.size(); ++i) {
        require(!i || entries[i - 1].id != entries[i].id);
        ++fanout[entries[i].id.front()];
    }
    std::vector<Byte> out;
    out.reserve(8 + 256 * 4 + entries.size() * 28 + 40);
    auto word = [&](uint32_t value) {
        auto big = htonl(value);
        auto* p = reinterpret_cast<const Byte*>(&big);
        out.insert(out.end(), p, p + 4);
    };
    word(0xff744f63);
    word(2);
    uint32_t cumulative = 0;
    for (auto n : fanout) word(cumulative += n);
    for (const auto& e : entries) out.insert(out.end(), e.id.begin(), e.id.end());
    for (const auto& e : entries) word(e.crc);
    for (const auto& e : entries) word(e.offset);
    out.insert(out.end(), checksum.begin(), checksum.end());
    auto trailer = digest(out);
    out.insert(out.end(), trailer.begin(), trailer.end());
    return out;
}

bool publish(const fs::path& idx, Bytes data) {
    // Link only a completed file. Even a concurrent writer cannot be replaced.
    auto tmp = idx.string() + ".tmp-XXXXXX";
    int fd = mkstemp(tmp.data());
    if (fd < 0) return false;
    while (!data.empty()) {
        auto n = write(fd, data.data(), data.size());
        if (n == -1 && errno == EINTR) continue;
        if (n <= 0) break;
        data = data.subspan(static_cast<size_t>(n));
    }
    bool complete = data.empty() && fchmod(fd, 0444) == 0;
    if (close(fd)) complete = false;
    bool ok = complete && link(tmp.c_str(), idx.c_str()) == 0;
    unlink(tmp.c_str());
    return ok;
}

} // namespace

// Use the incoming pack itself as a bounded-memory queue. The transport
// never waits for a file write in the worktree. Only expose bytes after the
// corresponding write to the pack has completed. pread leaves its offset alone.
struct PacketIndex::State {
    const int fd;
    BlobSink& sink;
    std::mutex mutex;
    std::condition_variable more;
    size_t written = 0;
    std::atomic<bool> sealed{false}, cancelled{false};
    std::array<Byte, 128 * 1024> window;
    Bytes unread;
    size_t offset = 0, early = 0;
    Budget budget;
    std::vector<Entry> entries;
    std::future<void> worker;

    State(int file, BlobSink& target) : fd(file), sink(target),
        worker(std::async(std::launch::async, [this] { scan_objects(); })) {}

    void close_input(bool abort) {
        {
            std::lock_guard lock(mutex);
            cancelled = abort;
            sealed = true;
        }
        more.notify_one();
    }

    Bytes peek(size_t minimum) {
        require(!cancelled.load(std::memory_order_relaxed));
        if (unread.size() >= minimum) return unread;
        std::unique_lock lock(mutex);
        more.wait(lock, [&] { return sealed || written >= offset + minimum; });
        require(!cancelled && written >= offset + minimum && written <= INT32_MAX);
        auto size = std::min(window.size(), written - offset);
        lock.unlock();
        size_t used = 0;
        while (used < minimum) {
            auto n = pread(fd, window.data() + used, size - used, offset + used);
            if (n < 0 && errno == EINTR) continue;
            require(n > 0);
            used += static_cast<size_t>(n);
        }
        unread = Bytes(window.data(), used);
        return unread;
    }

    void consume(size_t n) {
        unread = unread.subspan(n);
        offset += n;
    }

    void scan_objects() {
        auto header = peek(12);
        require(std::memcmp(header.data(), "PACK", 4) == 0);
        auto word = [&](size_t pos) {
            uint32_t n;
            std::memcpy(&n, header.data() + pos, sizeof n);
            return ntohl(n);
        };
        require(word(4) == 2 || word(4) == 3);
        size_t count = word(8);
        require(count <= max_entries);
        consume(12);
        Inflater inflater;
        Buffer scratch;
        GraphWriter writer{nullptr, &sink, {}};
        for (size_t i = 0; i < count; ++i) {
            // A bounded object header and offset fit in 16 bytes. Even the
            // last entry is followed by the 20-byte pack checksum.
            auto in = peek(16);
            auto entry = entry_header(in, static_cast<uint32_t>(offset), budget);
            consume(entry.data - entry.offset);
            auto* data = scratch.reserve(entry.size);
            inflater.unpack_next(*this, data, entry.size);
            if (entry.type != 6) {
                entry.id = scratch.id(entry.type, entry.size);
                writer.object(entry.id, entry.type, data, entry.size);
                if (entry.type == 3 && !sealed.load(std::memory_order_relaxed)) ++early;
            }
            entries.push_back(entry);
        }
    }
};

PacketIndex::PacketIndex(int fd, BlobSink& sink) : state_(std::make_unique<State>(fd, sink)) {}

PacketIndex::~PacketIndex() {
    if (state_->worker.valid()) {
        state_->close_input(true);
        state_->worker.wait();
    }
}

void PacketIndex::advance(size_t written) {
    {
        std::lock_guard lock(state_->mutex);
        state_->written = written;
    }
    state_->more.notify_one();
}

size_t PacketIndex::early_blobs() const { return state_->early; }

bool PacketIndex::finish(const fs::path& path, const fs::path& idx) {
    auto& s = *state_;
    s.close_input(false);
    try {
        s.worker.get();
        Mapping mapped(path);
        auto bytes = mapped.bytes();
        require(s.offset + 20 == bytes.size() && s.written == bytes.size());
        auto pack = bytes.first(s.offset);
        auto checksum = digest(pack);
        require(std::equal(checksum.begin(), checksum.end(), bytes.end() - 20));
        for (size_t i = 0; i < s.entries.size(); ++i) {
            auto& entry = s.entries[i];
            size_t end = i + 1 < s.entries.size() ? s.entries[i + 1].offset : s.offset;
            entry.crc = static_cast<uint32_t>(crc32(0, pack.data() + entry.offset,
                                                   static_cast<uInt>(end - entry.offset)));
        }
        resolve(pack, s.entries, 1, s.budget, nullptr, &s.sink);
        return publish(idx, build_index(s.entries, checksum));
    } catch (...) {
        return false;
    }
}

struct PackGraph::State : Closure {};

PackGraph::PackGraph() noexcept : state_(new (std::nothrow) State) {}
PackGraph::~PackGraph() = default;

void PackGraph::invalidate() noexcept {
    if (state_) state_->valid.store(false, std::memory_order_relaxed);
}

bool PackGraph::complete() const noexcept {
    if (!state_ || state_->active.load() || !state_->valid.load()) return false;
    bool any = false;
    auto check = [&](const Closure::Slot* slots, size_t count) {
        for (size_t i = 0; i < count; ++i) {
            unsigned flags = slots[i].flags.load(std::memory_order_acquire);
            if (!flags) continue;
            if (!(flags & Closure::present)) return false;
            any = true;
        }
        return true;
    };
    if (!check(state_->slots.get(), state_->size)) return false;
    if (state_->overflow && !check(state_->overflow.get(), Closure::capacity)) return false;
    return any && !state_->active.load() && state_->valid.load();
}

bool index_pack(const fs::path& path, const fs::path& idx, PackGraph* graph, BlobSink* sink) {
    Closure* state = graph ? graph->state_.get() : nullptr;
    if (state) ++state->active;
    bool ok = false;
    try {
        Mapping mapped(path);
        auto bytes = mapped.bytes();
        auto pack = bytes.first(bytes.size() - 20);
        require(std::memcmp(pack.data(), "PACK", 4) == 0);
        auto word = [&](size_t pos) {
            uint32_t n;
            std::memcpy(&n, pack.data() + pos, 4);
            return ntohl(n);
        };
        require(word(4) == 2 || word(4) == 3);
        size_t count = word(8);
        require(count <= max_entries && count <= (pack.size() - 12) / 9);
        if (state) state->prepare(count);
        size_t workers = std::clamp<size_t>(std::thread::hardware_concurrency(), 2, 12);
        // The fused fetch already parallelizes across packs. A second pool
        // per pack can send dozens of writers into the same directory.
        size_t chunks = sink ? 1 : std::min(workers * 4, 1 + pack.size() / (MiB / 8));
        if (chunks == 1) workers = 1;
        const bool overlap_hash = workers > 1 || (sink && pack.size() >= 4 * MiB);
        auto hash = std::async(overlap_hash ? std::launch::async : std::launch::deferred,
                               [pack] { return digest(pack); });
        std::vector<size_t> boundaries(chunks + 1, pack.size());
        boundaries.front() = 12;
        parallel(chunks - 1, workers, [&](size_t i, Inflater& z, Buffer& scratch, GraphWriter&) {
            boundaries[i + 1] = split(pack, pack.size() * (i + 1) / chunks, z, scratch);
        });
        std::sort(boundaries.begin(), boundaries.end());
        boundaries.erase(std::unique(boundaries.begin(), boundaries.end()), boundaries.end());
        std::vector<std::vector<Entry>> parts(boundaries.size() - 1);
        Budget budget;
        parallel(parts.size(), workers, [&](size_t i, Inflater& z, Buffer& scratch, GraphWriter& writer) {
            parts[i] = scan(pack, boundaries[i], boundaries[i + 1], z, scratch, budget, writer);
        }, state, sink);
        auto checksum = hash.get();
        require(std::equal(checksum.begin(), checksum.end(), bytes.end() - 20));
        require(budget.entries == count);
        std::vector<Entry> entries;
        if (parts.size() == 1) entries = std::move(parts.front());
        else {
            entries.reserve(count);
            for (auto& part : parts) entries.insert(entries.end(), part.begin(), part.end());
        }
        parts.clear();
        resolve(pack, entries, workers, budget, state, sink);
        ok = publish(idx, build_index(entries, checksum));
    } catch (...) {
    }
    if (!ok && graph) graph->invalidate();
    if (state) --state->active;
    return ok;
}

} // namespace tachyon
