#include "transport.hpp"

#include "http.hpp"
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <cstring>
#include <functional>
#include <set>
#include <stdexcept>
#include <string_view>
#include <system_error>

namespace tachyon {
namespace {

using std::string_view;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

bool valid_oid(string_view id) {
    return id.size() == 40 && id.find_first_not_of("0123456789abcdef") == id.npos &&
           id.find_first_not_of('0') != id.npos;
}

// Apply Git's check-ref-format rules before these names can reach the filesystem.
bool valid_ref(string_view name) {
    if (!(name.starts_with("refs/heads/") || name.starts_with("refs/tags/")) ||
        name.size() > 4096 || name.ends_with('.') || name.contains("..") ||
        name.contains("@{") || name.find_first_of("~^:?*[\\") != name.npos)
        return false;
    for (unsigned char ch : name)
        if (ch <= ' ' || ch == 127) return false;
    for (;;) {
        const auto end = name.find('/');
        auto part = name.substr(0, end);
        if (part.empty() || part.front() == '.' || part.ends_with(".lock")) return false;
        if (end == name.npos) return true;
        name.remove_prefix(end + 1);
    }
}

std::string endpoint(string_view url) {
    constexpr string_view base = "https://github.com/";
    require(url.starts_with(base), "unsupported Git host");
    url.remove_prefix(base.size());
    if (url.ends_with('/')) url.remove_suffix(1);
    const auto slash = url.find('/');
    auto valid = [](string_view part) {
        return !part.empty() && part != "." && part != ".." &&
               part.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                                      "0123456789._-") == part.npos;
    };
    require(slash != url.npos && valid(url.substr(0, slash)) && valid(url.substr(slash + 1)),
            "unsupported GitHub URL");
    return std::string(base) + std::string(url) + (url.ends_with(".git") ? "" : ".git") +
           "/git-upload-pack";
}

std::string packet(string_view line) {
    constexpr string_view hex = "0123456789abcdef";
    auto n = line.size() + 5; // header and LF
    require(n <= 65520, "oversized Git request packet");
    std::string result(4, '0');
    for (int i = 3; i >= 0; --i, n >>= 4) result[i] = hex[n & 15];
    return result.append(line).append("\n");
}

// A curl delivery may split any part of a pkt-line, including the length.
// Keep only one packet in memory, regardless of how large the pack gets.
struct Decoder {
    std::function<void(string_view, bool)> receive;
    std::array<char, 65520> buffer;
    std::size_t used = 0, target = 4;
    bool flushed = false;

    explicit Decoder(std::function<void(string_view, bool)> fn) : receive(std::move(fn)) {}

    void feed(string_view bytes) {
        while (!bytes.empty()) {
            require(!flushed, "data after Git flush");
            const auto count = std::min(bytes.size(), target - used);
            std::memcpy(buffer.data() + used, bytes.data(), count);
            used += count;
            bytes.remove_prefix(count);
            if (used != target) continue;
            if (target == 4) {
                unsigned n = 0;
                auto end = buffer.data() + 4;
                const auto parsed = std::from_chars(buffer.data(), end, n, 16);
                require(parsed.ec == std::errc{} && parsed.ptr == end && n <= buffer.size(),
                        "bad Git packet length");
                if (n > 4) {
                    target = n;
                    continue;
                }
                if (n == 0) flushed = true;
                else if (n == 1) receive({}, true);
                else throw std::runtime_error("unexpected Git control packet");
            } else {
                receive(string_view(buffer.data() + 4, used - 4), false);
            }
            target = 4;
            used = 0;
        }
    }

};

void post(const std::string& url, const std::string& body, Decoder& reply) {
    upload_pack(endpoint(url), body, [&](string_view bytes) { reply.feed(bytes); });
    require(reply.flushed && reply.used == 0, "incomplete Git response");
}

void write_all(int fd, string_view data) {
    while (!data.empty()) {
        auto n = ::write(fd, data.data(), data.size());
        if (n == -1 && errno == EINTR) continue;
        if (n < 0) throw std::system_error(errno, std::generic_category(), "write pack");
        require(n != 0, "short pack write");
        data.remove_prefix(static_cast<std::size_t>(n));
    }
}

} // namespace

Remote advertise(const std::string& url, bool head_only, bool tags) {
    Remote remote;
    std::size_t remaining = 64 * 1024 * 1024;
    Decoder reply([&](string_view line, bool delimiter) {
        require(!delimiter && line.size() <= remaining, "unexpected ls-refs response");
        remaining -= line.size();
        if (line.ends_with('\n')) line.remove_suffix(1);
        auto oid = line.substr(0, 40);
        require(valid_oid(oid) && line.size() > 41 && line[40] == ' ', "bad remote object ID");
        line.remove_prefix(41);
        if (line.starts_with("HEAD ")) {
            constexpr string_view prefix = "HEAD symref-target:";
            require(remote.head.empty() && line.starts_with(prefix), "invalid remote HEAD");
            remote.head = oid;
            remote.branch = line.substr(prefix.size());
        } else if (line.starts_with("refs/heads/") || line.starts_with("refs/tags/")) {
            auto sep = line.find(" peeled:");
            if (sep != line.npos) {
                auto target = line.substr(sep + 8);
                line = line.substr(0, sep);
                require(line.starts_with("refs/tags/") && valid_oid(target), "invalid peeled tag");
                remote.peeled.emplace(line, target);
            }
            require(valid_ref(line) && remote.refs.size() < 500000 &&
                    remote.refs.emplace(line, oid).second, "invalid or duplicate remote ref");
        }
    });
    std::string request = packet("command=ls-refs") + "0001" + packet("symrefs") +
                          packet("ref-prefix HEAD");
    if (!head_only) request += packet("peel") + packet("ref-prefix refs/heads/");
    if (tags) request += packet("ref-prefix refs/tags/");
    post(url, request + "0000", reply);
    if (head_only && valid_ref(remote.branch)) remote.refs.emplace(remote.branch, remote.head);
    auto target = remote.refs.find(remote.branch);
    require(remote.branch.starts_with("refs/heads/") && target != remote.refs.end() &&
            target->second == remote.head, "missing or inconsistent default branch");
    return remote;
}

namespace {

std::vector<std::string> request_pack(const std::string& url, const std::set<std::string>& wants,
                                      int output_fd, string_view shallow_head, string_view filter,
                                      const std::vector<std::string>& haves, bool follow_tags = false,
                                      bool thin = false, const std::function<void(size_t)>& progress = {}) {
    require(!wants.empty(), "no objects requested");
    std::string body = packet("command=fetch") + "0001" + packet("no-progress") + packet("ofs-delta");
    if (follow_tags) body += packet("include-tag");
    if (thin && !haves.empty()) body += packet("thin-pack");
    if (!shallow_head.empty()) body += packet("deepen 1");
    if (!filter.empty()) {
        require(filter.size() <= 64 &&
                filter.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789:-") == filter.npos,
                "unsupported object filter");
        body += packet("filter " + std::string(filter));
    }
    for (const auto& oid : wants) {
        require(valid_oid(oid), "invalid want ID");
        body += packet("want " + oid);
    }
    // Independent packs are the default. Thin ranges must resolve any
    // external delta bases from their predecessors before publication.
    for (const auto& oid : haves) {
        require(valid_oid(oid), "invalid have ID");
        body += packet("have " + oid);
    }
    body += packet("done") + "0000";

    enum class Section { header, shallow, pack_header, pack };
    auto section = Section::header;
    std::vector<std::string> shallow;
    std::size_t written = 0;
    Decoder reply([&](string_view line, bool delimiter) {
        if (delimiter) {
            require(section == Section::shallow, "unexpected fetch delimiter");
            section = Section::pack_header;
        } else if (section == Section::pack) {
            if (line.front() == 2) return; // progress or keepalive
            require(line.front() == 1, "remote error or unknown Git sideband");
            line.remove_prefix(1);
            write_all(output_fd, line);
            written += line.size();
            if (progress) progress(written);
        } else {
            if (line.ends_with('\n')) line.remove_suffix(1);
            if (section == Section::shallow) {
                require(shallow.empty() && line.starts_with("shallow ") &&
                        line.substr(8) == shallow_head, "invalid depth-one boundary");
                shallow.emplace_back(shallow_head);
            } else if (section == Section::header && !shallow_head.empty() && line == "shallow-info") {
                section = Section::shallow;
            } else {
                require(line == "packfile", "expected Git packfile section");
                section = Section::pack;
            }
        }
    });
    post(url, body, reply);
    require(section == Section::pack && written >= 32, "missing Git pack");
    return shallow;
}

} // namespace

std::vector<std::string> fetch_pack(const std::string& url, const Remote& remote,
                                    bool depth_one, int output_fd, const std::string& filter,
                                    bool single, bool tags) {
    std::set<std::string> wants{remote.head};
    if (!depth_one && !single)
        for (const auto& [name, oid] : remote.refs) wants.insert(oid);
    return request_pack(url, wants, output_fd,
                        depth_one ? string_view(remote.head) : string_view{}, filter, {},
                        (depth_one || single) && tags);
}

void fetch_objects(const std::string& url, const std::vector<std::string>& wants, int output_fd,
                   const std::vector<std::string>& haves, bool thin, const std::function<void(size_t)>& progress) {
    request_pack(url, {wants.begin(), wants.end()}, output_fd, {}, {}, haves, false, thin, progress);
}

} // namespace tachyon
