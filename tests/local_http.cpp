// Test-only replacement for the libcurl adapter. Exercise real protocol v2
// packets without a listener, credentials, or GitHub access.
#include "http.hpp"
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <stdexcept>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>

namespace tachyon {
void upload_pack(const std::string& endpoint, const std::string& request, const Receiver& receive) {
    auto body = request;
    if (endpoint != "https://github.com/fixture/sample.git/git-upload-pack")
        throw std::runtime_error("bad fixture URL");
    if (auto pin = std::getenv("TEST_PIN_WANT")) {
        if (!body.contains("command=fetch\n") || body.contains("include-tag\n") ||
            (body.contains("deepen ") && (!body.contains("deepen 1\n") ||
             !body.contains(std::string("want ") + pin + "\n") ||
             body.find("want ") != body.rfind("want "))))
            throw std::runtime_error("unexpected request for pinned clone");
        // Simulate a server returning a valid depth-one pack for a different
        // (moving) tip, after checking what the client actually requested.
        if (auto other = std::getenv("TEST_SWAP_WANT"); other && body.contains("deepen 1\n"))
            body.replace(body.find("want ") + 5, 40, other);
    }
    if (auto ready = std::getenv("TEST_PAUSE")) {
        if (auto f = fopen(ready, "wx")) fclose(f);
        sleep(30);
        throw std::runtime_error("expected interrupt");
    }
    if (std::getenv("TEST_BAD_PACKET")) {
        receive("000aattr");
        return;
    }
    if (std::getenv("TEST_FULL_ONLY") &&
        (body.contains("filter ") || body.contains("deepen ")))
        throw std::runtime_error("unexpected clone restriction");
    if (std::getenv("TEST_FAIL_BASE") && body.contains("command=fetch") &&
        !body.contains("have "))
        throw std::runtime_error("failed first range");
    auto source = std::getenv("TEST_ORIGIN");
    auto close_file = [](FILE* f) { fclose(f); };
    using File = std::unique_ptr<FILE, decltype(close_file)>;
    File in(tmpfile(), close_file), out(tmpfile(), close_file);
    if (!source || !in || !out || fwrite(body.data(), 1, body.size(), in.get()) != body.size())
        throw std::runtime_error("fixture unavailable");
    // The child reads the descriptor directly. FTLC's buffered rewind alone
    // can leave the kernel file position at the end of the request.
    if (fflush(in.get()) || lseek(fileno(in.get()), 0, SEEK_SET) < 0)
        throw std::runtime_error("cannot rewind fixture input");
    auto pid = fork();
    if (pid == 0) {
        if (dup2(fileno(in.get()), 0) == -1 || dup2(fileno(out.get()), 1) == -1) _exit(127);
        execl("/usr/bin/git", "git", "upload-pack", "--stateless-rpc", source, nullptr);
        _exit(127);
    }
    int status;
    if (pid < 0 || waitpid(pid, &status, 0) != pid || status != 0)
        throw std::runtime_error("upload-pack fixture failed");
    const bool object_request = body.contains("command=fetch") && !body.contains("deepen ");
    if (std::getenv("TEST_BAD_TRAILER") && object_request) {
        // Flip the last checksum byte immediately before the flush packet.
        // This leaves all compressed objects and packet framing intact.
        auto fd = fileno(out.get());
        auto pos = lseek(fd, -5, SEEK_END);
        char tail[5];
        if (pos < 0 || pread(fd, tail, 5, pos) != 5 || std::string_view(tail + 1, 4) != "0000")
            throw std::runtime_error("unexpected end of fixture response");
        tail[0] ^= 1;
        if (pwrite(fd, tail, 1, pos) != 1) throw std::runtime_error("cannot damage fixture checksum");
    }
    rewind(out.get());
    static std::atomic<bool> interrupted = false;
    auto interrupt = std::getenv("TEST_INTERRUPT_PACK");
    bool drop = interrupt && object_request &&
                (std::string_view(interrupt) == "always" || !interrupted.exchange(true));
    // In the packet test each blob response has over 512 KiB of data.
    // Hold every lane mid-response until Python verifies a private file.
    auto gate = object_request ? std::getenv("TEST_PACKET_RELEASE") : nullptr;
    size_t sent = 0;
    // The first two packets split even the length prefix. The bulk of the
    // pack crosses a different boundary on almost every read.
    std::array<char, 373> chunk;
    size_t size = 1;
    while (auto n = fread(chunk.data(), 1, size, out.get())) {
        receive({chunk.data(), n});
        sent += n;
        if (gate && sent >= 256 * 1024) {
            std::fprintf(stderr, "fixture: holding packet response\n");
            for (int i = 0; access(gate, F_OK) != 0; ++i) {
                if (i == 1000) throw std::runtime_error("timed out waiting for staged blob");
                std::this_thread::sleep_for(std::chrono::milliseconds(10));
            }
            gate = nullptr;
        }
        if (drop && !gate && sent >= 64)
            throw InterruptedTransfer("simulated connection loss");
        if (size < chunk.size()) size = std::min(size + 7, chunk.size());
    }
    if (gate) throw std::runtime_error("packet fixture too small to pause");
}
}
