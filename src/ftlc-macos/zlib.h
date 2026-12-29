#pragma once
// zlib's public LP64 ABI in the Apple SDK. FTLC targets a 64-bit process.
using Bytef = unsigned char;
using uInt = unsigned int;
using uLong = unsigned long;
struct z_stream {
    Bytef* next_in;
    uInt avail_in;
    uLong total_in;
    Bytef* next_out;
    uInt avail_out;
    uLong total_out;
    char* msg;
    void *state, *zalloc, *zfree, *opaque;
    int data_type;
    uLong adler, reserved;
};
static_assert(sizeof(z_stream) == 112);
inline constexpr int Z_NO_FLUSH = 0, Z_FINISH = 4, Z_OK = 0, Z_STREAM_END = 1;
#define TG_ZAPI(name) __attribute__((import_module("/usr/lib/libz.1.dylib"), import_name(#name)))
extern "C" {
    const char* zlibVersion() TG_ZAPI(zlibVersion);
    int inflateInit_(z_stream*, const char*, int) TG_ZAPI(inflateInit_);
    int inflateReset(z_stream*) TG_ZAPI(inflateReset);
    int inflate(z_stream*, int) TG_ZAPI(inflate);
    int inflateEnd(z_stream*) TG_ZAPI(inflateEnd);
    uLong crc32(uLong, const Bytef*, uInt) TG_ZAPI(crc32);
}
#undef TG_ZAPI
inline int inflateInit(z_stream* z) { return inflateInit_(z, zlibVersion(), sizeof(*z)); }
