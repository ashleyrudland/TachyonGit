// Run the proof before publication, without a Git fallback masking its result.
#include "fast_index.hpp"

#include <future>
#include <string>
#include <vector>

int main(int argc, char** argv) {
    tachyon::PackGraph graph;
    if (graph.complete()) return 3;
    std::vector<std::future<bool>> workers;
    for (int i = 1; i < argc; ++i) {
        workers.push_back(std::async(std::launch::async, [&, path = std::string(argv[i])] {
            return tachyon::index_pack(path, path + ".idx", &graph);
        }));
    }
    bool indexed = true;
    for (auto& worker : workers) indexed &= worker.get();
    bool complete = graph.complete();
    graph.invalidate();
    if (graph.complete() || (!indexed && complete)) return 3;
    if (!indexed) return 2;
    return complete ? 0 : 1;
}
