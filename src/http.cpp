#include "http.hpp"
#include <curl/curl.h>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <memory>
#include <stdexcept>

namespace tachyon {
namespace {
using std::string_view;
using Clock = std::chrono::steady_clock;
const auto epoch = Clock::now();

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// libcurl's timing milestones are cumulative from this request's start.
// The process-relative clock lets simultaneous requests be plotted together.
struct TransferTrace {
    bool fetch;
    Clock::time_point start;
    size_t received = 0;
    size_t matched = 0;
    double first_pack = -1;

    void observe(string_view bytes) noexcept {
        received += bytes.size();
        if (!fetch || first_pack >= 0) return;
        // Search for sideband 1 followed by the pack signature, including
        // when curl splits it across callbacks. Never retain payload data.
        constexpr string_view magic = "\1PACK";
        for (char c : bytes) {
            if (c == magic[matched]) ++matched;
            else matched = c == magic.front() ? 1 : 0;
            if (matched == magic.size()) {
                first_pack = std::chrono::duration<double>(Clock::now() - start).count();
                return;
            }
        }
    }

    void report(CURL* h, CURLcode status, size_t sent) const noexcept {
        auto elapsed = std::chrono::duration<double>(Clock::now() - epoch).count();
        auto timing = [h](CURLINFO field) {
            double seconds = 0;
            return curl_easy_getinfo(h, field, &seconds) == CURLE_OK ? seconds : -1.0;
        };
        long code = 0, connections = 0;
        curl_easy_getinfo(h, CURLINFO_RESPONSE_CODE, &code);
        curl_easy_getinfo(h, CURLINFO_NUM_CONNECTS, &connections);
        char pack[32] = "null";
        if (first_pack >= 0) std::snprintf(pack, sizeof pack, "%.6f", first_pack);
        // One stdio call per request keeps concurrent traces on separate lines.
        std::fprintf(stderr,
                     R"({"event":"tachyon_http","command":"%s","elapsed_s":%.6f,)"
                     R"("lookup_s":%.6f,"connect_s":%.6f,"tls_s":%.6f,"first_byte_s":%.6f,)"
                     R"("first_pack_s":%s,"total_s":%.6f,"request_bytes":%zu,"response_bytes":%zu,)"
                     R"("new_connections":%ld,"http_status":%ld,"curl_status":%d})" "\n",
                     fetch ? "fetch" : "ls-refs", elapsed, timing(CURLINFO_NAMELOOKUP_TIME),
                     timing(CURLINFO_CONNECT_TIME), timing(CURLINFO_APPCONNECT_TIME),
                     timing(CURLINFO_STARTTRANSFER_TIME), pack, timing(CURLINFO_TOTAL_TIME),
                     sent, received, connections, code, static_cast<int>(status));
    }
};

struct Delivery {
    const Receiver& receive;
    TransferTrace* trace;
    std::exception_ptr error;
    static size_t write(char* data, size_t size, size_t count, void* ctx) noexcept {
        auto& self = *static_cast<Delivery*>(ctx);
        try {
            if (self.trace) self.trace->observe({data, size * count});
            self.receive({data, size * count});
            return size * count;
        } catch (...) {
            self.error = std::current_exception();
            return 0;
        }
    }
};

void check(CURLcode status) {
    if (status != CURLE_OK) throw std::runtime_error(curl_easy_strerror(status));
}

} // namespace

// GitHub speaks stateless protocol v2. Send the basic ls-refs request directly
// to save a discovery round trip. Fail closed if this endpoint isn't supported.
void upload_pack(const std::string& target, const std::string& body, const Receiver& receive) {
    auto* flag = std::getenv("TACHYON_TRACE");
    TransferTrace trace{body.size() >= 4 && string_view(body).substr(4).starts_with("command=fetch\n"), {}};
    Delivery reply{receive, flag && string_view(flag) == "1" ? &trace : nullptr, {}};
    static const auto initialized = curl_global_init(CURL_GLOBAL_DEFAULT);
    check(initialized);
    // curl_easy_reset preserves the connection and DNS caches for fetch.
    thread_local std::unique_ptr<CURL, decltype(&curl_easy_cleanup)> client(
        curl_easy_init(), curl_easy_cleanup);
    auto* h = client.get();
    require(h, "curl initialization failed");
    curl_easy_reset(h);
    std::unique_ptr<curl_slist, decltype(&curl_slist_free_all)> headers(nullptr, curl_slist_free_all);
    for (auto* header : {"Git-Protocol: version=2", "Content-Type: application/x-git-upload-pack-request",
                         "Accept: application/x-git-upload-pack-result", "Expect:"}) {
        auto* list = curl_slist_append(headers.get(), header);
        require(list, "curl header allocation failed");
        headers.release();
        headers.reset(list);
    }
    check(curl_easy_setopt(h, CURLOPT_URL, target.c_str()));
    check(curl_easy_setopt(h, CURLOPT_HTTPHEADER, headers.get()));
    check(curl_easy_setopt(h, CURLOPT_USERAGENT, "TachyonGit/1"));
    check(curl_easy_setopt(h, CURLOPT_POSTFIELDSIZE_LARGE, static_cast<curl_off_t>(body.size())));
    check(curl_easy_setopt(h, CURLOPT_POSTFIELDS, body.data()));
    check(curl_easy_setopt(h, CURLOPT_NOSIGNAL, 1L));
    check(curl_easy_setopt(h, CURLOPT_CONNECTTIMEOUT, 15L));
    check(curl_easy_setopt(h, CURLOPT_LOW_SPEED_LIMIT, 1L));
    // A hosted checkout can retry one stalled pack without starting over.
    const long stall_seconds = std::getenv("TACHYON_ACTION_SHA") ? 30L : 120L;
    check(curl_easy_setopt(h, CURLOPT_LOW_SPEED_TIME, stall_seconds));
    check(curl_easy_setopt(h, CURLOPT_BUFFERSIZE, 256L * 1024));
    check(curl_easy_setopt(h, CURLOPT_FAILONERROR, 1L));
    check(curl_easy_setopt(h, CURLOPT_WRITEFUNCTION, &Delivery::write));
    check(curl_easy_setopt(h, CURLOPT_WRITEDATA, &reply));
    if (reply.trace) trace.start = Clock::now();
    const auto status = curl_easy_perform(h);
    if (reply.trace) trace.report(h, status, body.size());
    if (reply.error) std::rethrow_exception(reply.error);
    if (status == CURLE_OPERATION_TIMEDOUT || status == CURLE_PARTIAL_FILE || status == CURLE_RECV_ERROR)
        throw InterruptedTransfer(curl_easy_strerror(status));
    check(status);
    long code = 0;
    char* type = nullptr;
    check(curl_easy_getinfo(h, CURLINFO_RESPONSE_CODE, &code));
    check(curl_easy_getinfo(h, CURLINFO_CONTENT_TYPE, &type));
    require(code == 200 && type && string_view(type) == "application/x-git-upload-pack-result",
            "unexpected GitHub HTTP response");
}

} // namespace tachyon
