// Exercise libcurl and the host callback ABI on multiple simultaneous transfers.
#include "http.hpp"

#include <cstdlib>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

static void exercise(const std::string& origin, int worker) {
    std::string body = "0012command=fetch\n";
    body += std::to_string(worker) + std::string(300000, 'A' + worker);
    body[24] = '\0';
    auto verify = [&] {
        std::string response;
        tachyon::upload_pack(origin + "/ok", body, [&](std::string_view part) { response += part; });
        if (response != body) throw std::runtime_error("response differs from request");
    };
    verify();
    verify();
    try {
        tachyon::upload_pack(origin + "/ok", body, [](std::string_view) {
            throw std::runtime_error("receiver canceled");
        });
        std::abort();
    } catch (const std::runtime_error& error) {
        if (std::string_view(error.what()) != "receiver canceled") throw;
    }
    for (std::string path : {"/bad-type", "/bad-status", "/partial"}) {
        try {
            tachyon::upload_pack(origin + path, body, [](std::string_view) {});
            std::abort();
        } catch (const tachyon::InterruptedTransfer&) {
            if (path != "/partial") throw;
        } catch (const std::runtime_error&) {
            if (path == "/partial") throw;
        }
    }
    verify(); // A canceled or truncated response must not poison the next request.
}

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    std::vector<std::jthread> workers;
    for (int i = 0; i < 8; ++i) workers.emplace_back([&, i] { exercise(argv[1], i); });
    return 0;
}
