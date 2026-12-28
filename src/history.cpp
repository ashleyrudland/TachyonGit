#include "history.hpp"
#include <algorithm>
#include <array>
#include <charconv>
#include <map>
#include <optional>
#include <set>
#include <string_view>

namespace tachyon {
namespace {
using std::string;
using std::string_view;
struct Release {
    std::array<unsigned, 4> numbers{};
    string_view family;
    string name;
    bool prerelease = false;
};

// Match a consistent release series, e.g. v1.2.3, go1.23, curl-8_10_1.
// Suffixes stay near the corresponding release, instead of all being
// sent with HEAD in the last request. This is only a scheduling heuristic.
std::optional<Release> parse(const string& name) {
    if (!name.starts_with("refs/tags/")) return {};
    string_view s(name);
    s.remove_prefix(10);
    auto first = s.find_first_of("0123456789");
    if (first == s.npos || first > 32) return {};
    Release r;
    r.family = s.substr(0, first);
    s.remove_prefix(first);
    size_t n = 0;
    while (n < r.numbers.size()) {
        auto [end, error] = std::from_chars(s.data(), s.data()+s.size(), r.numbers[n]);
        if (error != std::errc{}) return {};
        ++n;
        s.remove_prefix(end-s.data());
        if (s.size() < 2 || (s[0] != '.' && s[0] != '_') || s[1] < '0' || s[1] > '9') break;
        s.remove_prefix(1);
    }
    if (n < 2) return {};
    r.name = name;
    r.prerelease = !s.empty();
    return r;
}
}

std::vector<Batch> history(const Remote& remote, size_t ranges) {
    if (ranges < 2 || ranges > 32) return {};
    std::map<string_view, std::vector<Release>> families;
    for (const auto& [name, oid] : remote.refs) {
        if (auto r = parse(name)) families[r->family].push_back(std::move(*r));
    }
    if (families.empty()) return {};
    auto& series = std::max_element(families.begin(), families.end(), [](const auto& a, const auto& b) {
        return a.second.size() < b.second.size();
    })->second;
    std::sort(series.begin(), series.end(), [](const Release& a, const Release& b) {
        if (a.numbers != b.numbers) return a.numbers < b.numbers;
        if (a.prerelease != b.prerelease) return a.prerelease;
        return a.name < b.name;
    });
    // Different release names sometimes identify the same object.
    std::set<string> assigned;
    std::erase_if(series, [&](const Release& r) { return !assigned.insert(remote.refs.at(r.name)).second; });
    ranges = std::min(ranges, series.size() / 8);
    if (ranges < 2) return {};
    std::vector<Batch> groups(ranges);
    std::vector<string> frontier;
    for (size_t i = 0; i < series.size(); ++i) {
        auto& group = groups[i * ranges / series.size()];
        if (i && group.wants.empty()) {
            const auto& prior = series[i-1].name;
            const auto& id = remote.peeled.contains(prior) ? remote.peeled.at(prior) : remote.refs.at(prior);
            if (std::find(frontier.begin(), frontier.end(), id) == frontier.end()) frontier.push_back(id);
            // Multiple exclusions help when patch releases live on side branches.
            group.haves.assign(frontier.rbegin(), frontier.rend());
        }
        group.wants.push_back(remote.refs.at(series[i].name));
    }
    for (const auto& [name, oid] : remote.refs)
        if (assigned.insert(oid).second) groups.back().wants.push_back(oid);
    return groups;
}
}
