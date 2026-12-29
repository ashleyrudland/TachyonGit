// FTLC emits static Linux executables. Run the system curl as a transport
// only. Packet decoding, indexing and verification stay in this process.
#include "../http.hpp"
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

extern char** environ;

namespace tachyon {
namespace {
using std::string_view;
using Clock = std::chrono::steady_clock;
const auto epoch = Clock::now();

struct Fd {
    int value;
    explicit Fd(int fd) : value(fd) {
        // Keep all source descriptors distinct from spawn's dup2 targets.
        if (fd >= 0 && fd <= STDERR_FILENO) {
            value = fcntl(fd, F_DUPFD_CLOEXEC, 3);
            close(fd);
        }
    }
    Fd(const Fd&) = delete;
    ~Fd() { if (value >= 0) close(value); }
};

// A seekable request lets curl consume a binary POST of any size without a
// writer thread. Keep metadata off the response pipe, even for partial packs.
void prepare(int input, string_view body) {
    while (!body.empty()) {
        auto n = write(input, body.data(), body.size());
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) throw std::runtime_error("cannot prepare curl request");
        body.remove_prefix(n);
    }
    if (lseek(input, 0, SEEK_SET) < 0) throw std::runtime_error("cannot rewind curl request");
}

struct Curl {
    pid_t pid = -1;

    Curl(const std::string& target, int input, int output, int metadata) {
#ifdef TACHYON_HTTP_LOOPBACK
        if (!target.starts_with("http://127.0.0.1:")) throw std::runtime_error("expected loopback server");
        const char* protocol = "=http";
#else
        if (!target.starts_with("https://github.com/")) throw std::runtime_error("unsupported Git host");
        const char* protocol = "=https";
#endif
        const char* argv[] = {
            "/usr/bin/curl", "-q", "--silent", "--fail", "--globoff", "--proto", protocol,
            "--disallow-username-in-url", "--connect-timeout", "15", "--speed-limit", "1",
            "--speed-time", std::getenv("TACHYON_ACTION_SHA") ? "30" : "120",
            "--user-agent", "TachyonGit/1", "-H", "Git-Protocol: version=2",
            "-H", "Content-Type: application/x-git-upload-pack-request",
            "-H", "Accept: application/x-git-upload-pack-result", "-H", "Expect:",
            "--data-binary", "@-", "--write-out",
            "%{stderr}%{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} "
            "%{time_starttransfer} %{time_total} %{num_connects}\n%{content_type}",
            "--url", target.c_str(), nullptr
        };
        posix_spawn_file_actions_t actions;
        if (posix_spawn_file_actions_init(&actions)) throw std::runtime_error("cannot prepare curl");
        bool ok = !posix_spawn_file_actions_adddup2(&actions, input, STDIN_FILENO) &&
                  !posix_spawn_file_actions_adddup2(&actions, output, STDOUT_FILENO) &&
                  !posix_spawn_file_actions_adddup2(&actions, metadata, STDERR_FILENO) &&
                  !posix_spawn(&pid, argv[0], &actions, nullptr, const_cast<char**>(argv), environ);
        posix_spawn_file_actions_destroy(&actions);
        if (!ok) throw std::runtime_error("cannot start curl");
    }
    Curl(const Curl&) = delete;

    int finish(bool cancel) noexcept {
        if (cancel) kill(pid, SIGKILL);
        int status = 0;
        pid_t result;
        do result = waitpid(pid, &status, 0); while (result < 0 && errno == EINTR);
        return result > 0 && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
    }
};

struct Trace {
    bool fetch;
    Clock::time_point start = Clock::now();
    size_t received = 0, matched = 0;
    double pack = -1;

    void observe(string_view bytes) noexcept {
        received += bytes.size();
        if (!fetch || pack >= 0) return;
        constexpr string_view magic = "\1PACK";
        for (char c : bytes) {
            matched = c == magic[matched] ? matched + 1 : c == magic.front() ? 1 : 0;
            if (matched == magic.size()) {
                pack = std::chrono::duration<double>(Clock::now() - start).count();
                return;
            }
        }
    }

    void report(const char* meta, int status, size_t sent) const noexcept {
        // Only numeric curl metrics enter the trace. Never print diagnostics,
        // URLs, headers, or payloads supplied by the server.
        double dns = -1, connect = -1, tls = -1, first = -1, total = -1;
        int code = 0, connections = 0;
        std::sscanf(meta, "%d %lf %lf %lf %lf %lf %d", &code, &dns, &connect, &tls, &first, &total, &connections);
        char first_pack[32] = "null";
        if (pack >= 0) std::snprintf(first_pack, sizeof first_pack, "%.6f", pack);
        auto elapsed = std::chrono::duration<double>(Clock::now() - epoch).count();
        std::fprintf(stderr,
            R"({"event":"tachyon_http","command":"%s","elapsed_s":%.6f,)"
            R"("lookup_s":%.6f,"connect_s":%.6f,"tls_s":%.6f,"first_byte_s":%.6f,)"
            R"("first_pack_s":%s,"total_s":%.6f,"request_bytes":%zu,"response_bytes":%zu,)"
            R"("new_connections":%d,"http_status":%d,"curl_status":%d})" "\n",
            fetch ? "fetch" : "ls-refs", elapsed, dns, connect, tls, first, first_pack, total,
            sent, received, connections, code, status);
    }
};
} // namespace

void upload_pack(const std::string& target, const std::string& body, const Receiver& receive) {
    Fd input(memfd_create("tgit-request", MFD_CLOEXEC));
    Fd metadata(memfd_create("tgit-response-info", MFD_CLOEXEC));
    int pipefd[2];
    if (input.value < 0 || metadata.value < 0 || pipe2(pipefd, O_CLOEXEC))
        throw std::runtime_error("cannot open curl streams");
    Fd reader(pipefd[0]), writer(pipefd[1]);
    if (reader.value < 0 || writer.value < 0) throw std::runtime_error("cannot open curl pipe");
    prepare(input.value, body);
    auto* setting = std::getenv("TACHYON_TRACE");
    bool tracing = setting && string_view(setting) == "1";
    Trace trace{body.size() >= 4 && string_view(body).substr(4).starts_with("command=fetch\n")};
    Curl curl(target, input.value, writer.value, metadata.value);
    close(writer.value);
    writer.value = -1;
    try {
        char buffer[65536];
        for (;;) {
            auto n = read(reader.value, buffer, sizeof buffer);
            if (n < 0 && errno == EINTR) continue;
            if (n < 0) throw std::runtime_error("cannot read curl response");
            if (!n) break;
            string_view bytes(buffer, static_cast<size_t>(n));
            if (tracing) trace.observe(bytes);
            receive(bytes);
        }
    } catch (...) {
        curl.finish(true);
        if (tracing) trace.report("", 23, body.size()); // CURLE_WRITE_ERROR
        throw;
    }
    int status = curl.finish(false);
    char info[512]{};
    ssize_t n;
    do n = pread(metadata.value, info, sizeof info - 1, 0); while (n < 0 && errno == EINTR);
    if (tracing) trace.report(info, status, body.size());
    if (status == 18 || status == 28 || status == 56)
        throw InterruptedTransfer("interrupted curl transfer");
    if (status != 0) throw std::runtime_error("curl transfer failed");
    string_view response(info, n > 0 ? static_cast<size_t>(n) : 0);
    if (!response.starts_with("200 ") || n == sizeof info - 1 ||
        !response.ends_with("\napplication/x-git-upload-pack-result"))
        throw std::runtime_error("unexpected GitHub HTTP response");
}
} // namespace tachyon
