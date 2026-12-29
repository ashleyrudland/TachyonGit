// Offline, benchmark-only replacement for the HTTP adapter. Replay the exact
// packet stream requested by the pinned clone, without a server or a socket.
#include "http.hpp"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <map>
#include <vector>

namespace tachyon {
namespace {
namespace fs = std::filesystem;
using std::string;
using std::string_view;

void check(bool ok) {
    if (!ok) throw std::runtime_error("invalid replay fixture or request");
}

struct Batch {
    fs::path pack;
    string wants;
};

struct Recording {
    string pin;
    std::map<string, Batch, std::less<>> batches;

    Recording() {
        auto folder = std::getenv("TG_REPLAY");
        auto sha = std::getenv("TACHYON_ACTION_SHA");
        check(folder && *folder && sha && *sha);
        pin = sha;
        bool metadata = false;
        for (const auto& item : fs::directory_iterator(folder)) {
            auto path = item.path();
            if (path.extension() != ".wants") continue;
            auto name = path.stem().string();
            check(name == "meta" || (!name.empty() && name.find_first_not_of("0123456789") == string::npos));
            std::ifstream input(path);
            std::vector<string> ids;
            for (string id; std::getline(input, id);) {
                check(id.size() == 40 && id.find_first_not_of("0123456789abcdef") == string::npos &&
                      id.find_first_not_of('0') != string::npos);
                ids.push_back(std::move(id));
            }
            check(input.eof() && !ids.empty());
            // request_pack emits its wants from a sorted set. Check the full
            // canonical wire representation even when a manifest is in BFS order.
            std::sort(ids.begin(), ids.end());
            check(std::adjacent_find(ids.begin(), ids.end()) == ids.end());
            if (name == "meta") {
                check(ids.size() == 1 && ids.front() == pin);
                metadata = true;
            } else check(!std::binary_search(ids.begin(), ids.end(), pin));
            Batch batch{path.replace_extension(".pack"), {}};
            check(fs::is_regular_file(batch.pack));
            batch.wants.reserve(ids.size() * 50);
            for (const auto& id : ids) batch.wants.append("0032want ").append(id).append("\n");
            check(batches.emplace(ids.front(), std::move(batch)).second);
        }
        check(metadata);
    }
};
} // namespace

void upload_pack(const string&, const string& request, const Receiver& receive) {
    static const Recording recording;
    constexpr string_view prefix = "0012command=fetch\n00010010no-progress\n000eofs-delta\n";
    constexpr string_view shallow = "000ddeepen 1\n0015filter blob:none\n";
    constexpr string_view done = "0009done\n0000";
    string_view body = request;
    check(body.starts_with(prefix) && body.ends_with(done));
    body.remove_prefix(prefix.size());
    body.remove_suffix(done.size());
    bool meta = body.starts_with(shallow);
    if (meta) body.remove_prefix(shallow.size());
    check(body.starts_with("0032want "));
    auto first = body.substr(9, 40);
    auto it = recording.batches.find(first);
    check(it != recording.batches.end() && it->second.wants == body && meta == (first == recording.pin));
    std::ifstream pack(it->second.pack, std::ios::binary);
    check(pack.is_open());
    if (meta) receive("0011shallow-info\n0035shallow " + recording.pin + "\n0001");
    receive("000dpackfile\n");
    std::array<char, 65520> packet;
    packet[4] = 1; // Sideband 1 carries pack bytes.
    while (pack.read(packet.data() + 5, packet.size() - 5) || pack.gcount()) {
        auto size = static_cast<size_t>(pack.gcount()) + 5;
        for (unsigned i = 0; i < 4; ++i)
            packet[i] = "0123456789abcdef"[(size >> (12 - i * 4)) & 15];
        receive({packet.data(), size});
    }
    check(pack.eof() && !pack.bad());
    receive("0000");
}
} // namespace tachyon
