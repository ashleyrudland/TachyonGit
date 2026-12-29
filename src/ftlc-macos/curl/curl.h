#pragma once
// Minimal libcurl stable ABI used by src/http.cpp on Darwin arm64.
#include <cstddef>
#include <cstdint>
using CURL = void;
using CURLcode = int;
using CURLINFO = int;
using curl_off_t = long long;
struct curl_slist;
constexpr long CURL_GLOBAL_DEFAULT = 3;
constexpr int CURLE_OK = 0, CURLE_PARTIAL_FILE = 18, CURLE_OPERATION_TIMEDOUT = 28, CURLE_RECV_ERROR = 56;
constexpr int CURLOPT_WRITEDATA = 10001, CURLOPT_URL = 10002, CURLOPT_WRITEFUNCTION = 20011,
    CURLOPT_POSTFIELDS = 10015, CURLOPT_USERAGENT = 10018, CURLOPT_LOW_SPEED_LIMIT = 19,
    CURLOPT_LOW_SPEED_TIME = 20, CURLOPT_HTTPHEADER = 10023, CURLOPT_FAILONERROR = 45,
    CURLOPT_CONNECTTIMEOUT = 78, CURLOPT_BUFFERSIZE = 98, CURLOPT_NOSIGNAL = 99,
    CURLOPT_POSTFIELDSIZE_LARGE = 30120;
constexpr CURLINFO CURLINFO_RESPONSE_CODE = 0x200002, CURLINFO_TOTAL_TIME = 0x300003,
    CURLINFO_NAMELOOKUP_TIME = 0x300004, CURLINFO_CONNECT_TIME = 0x300005,
    CURLINFO_STARTTRANSFER_TIME = 0x300011, CURLINFO_CONTENT_TYPE = 0x100012,
    CURLINFO_NUM_CONNECTS = 0x20001a, CURLINFO_APPCONNECT_TIME = 0x300021;
#define TG_CURL(name) __attribute__((import_module("/usr/lib/libcurl.4.dylib"), import_name(#name)))
extern "C" {
    CURLcode curl_global_init(long) TG_CURL(curl_global_init);
    CURL* curl_easy_init() TG_CURL(curl_easy_init);
    void curl_easy_reset(CURL*) TG_CURL(curl_easy_reset);
    void curl_easy_cleanup(CURL*) TG_CURL(curl_easy_cleanup);
    CURLcode curl_easy_perform(CURL*) TG_CURL(curl_easy_perform);
    const char* curl_easy_strerror(CURLcode) TG_CURL(curl_easy_strerror);
    curl_slist* curl_slist_append(curl_slist*, const char*) TG_CURL(curl_slist_append);
    void curl_slist_free_all(curl_slist*) TG_CURL(curl_slist_free_all);
    // On Apple arm64, varargs start on the stack. Fill x2..x7 so the
    // single argument used here goes to [sp] even with a fixed prototype.
    CURLcode tg_setopt(CURL*, int, long, long, long, long, long, long, uintptr_t) TG_CURL(curl_easy_setopt);
    CURLcode tg_getinfo(CURL*, int, long, long, long, long, long, long, void*) TG_CURL(curl_easy_getinfo);
    void* tg_host_symbol(void*, const char*) __attribute__((import_name("dlsym")));
}
#undef TG_CURL
inline CURLcode curl_easy_getinfo(CURL* client, CURLINFO key, void* out) {
    return tg_getinfo(client, key, 0, 0, 0, 0, 0, 0, out);
}
template<class T>
inline CURLcode curl_easy_setopt(CURL* client, int key, T value) {
    return tg_setopt(client, key, 0, 0, 0, 0, 0, 0, (uintptr_t)value);
}
// FTLC function pointers are integer IDs. Export a real C callback for
// curl_easy_perform, which delivers responses synchronously on this thread.
using tg_write_fn = size_t(*)(char*, size_t, size_t, void*) noexcept;
inline thread_local tg_write_fn tg_writer;
extern "C" size_t tg_curl_write(char*, size_t, size_t, void*) __attribute__((export_name("tg_curl_write")));
extern "C" size_t tg_curl_write(char* p, size_t n, size_t size, void* ctx) {
    return tg_writer(p, n, size, ctx);
}
inline CURLcode curl_easy_setopt(CURL* client, int key, tg_write_fn callback) {
    static void* const entry = tg_host_symbol((void*)-2, "tg_curl_write");
    if (!entry || key != CURLOPT_WRITEFUNCTION) return 43;
    tg_writer = callback;
    return curl_easy_setopt(client, key, entry);
}
