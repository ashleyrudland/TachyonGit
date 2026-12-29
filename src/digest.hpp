#pragma once
#include <cstddef>
#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
#elif defined(__FTLC__)
#include "../third_party/sha1dc/sha1.h"
#else
#include <openssl/sha.h>
#endif

namespace tachyon {
// Pack and index trailers and object reads. Incoming objects always use SHA1DC.
inline bool git_digest(const void* data, size_t size, unsigned char* out) {
#ifdef __APPLE__
    return CC_SHA1(data, static_cast<CC_LONG>(size), out) != nullptr;
#elif defined(__FTLC__)
    SHA1_CTX ctx;
    SHA1DCInit(&ctx);
    SHA1DCUpdate(&ctx, static_cast<const char*>(data), size);
    return SHA1DCFinal(out, &ctx) == 0;
#else
    return SHA1(static_cast<const unsigned char*>(data), size, out) != nullptr;
#endif
}
}
