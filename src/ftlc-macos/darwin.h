#pragma once
#if !defined(__APPLE__) || !defined(__aarch64__) || !defined(__FTLC__)
#error "These library bindings require FTLC on Apple Silicon"
#endif
#include <errno.h>
#include <fcntl.h>

// FTLC 0.5.2 supplies fstatfs and *at primitives except for these imports.
// Use the SDK signatures and convert errors through FTLC's Darwin runtime.
extern "C" int tg_darwin_renamex_np(const char*, const char*, unsigned) __attribute__((import_name("renamex_np")));
extern "C" int tg_darwin_mkdirat(int, const char*, unsigned short) __attribute__((import_name("mkdirat")));
extern "C" int tg_darwin_clonefileat(int, const char*, int, const char*, unsigned) __attribute__((import_name("clonefileat")));
#ifndef RENAME_EXCL
#define RENAME_EXCL 0x00000004u
#endif
#ifndef CLONE_NOFOLLOW
#define CLONE_NOFOLLOW 0x0001u
#define CLONE_NOOWNERCOPY 0x0002u
#endif
extern "C" long __ftl_mac_ret(long);
// The Darwin SDK uses -2 for AT_FDCWD. FTLC exposes the Linux value.
inline int tg_darwin_dir(int dir) { return dir == AT_FDCWD ? -2 : dir; }
inline int tg_darwin_result(int result) {
    if (result == -1) {
        errno = -__ftl_mac_ret(result);
    }
    return result;
}
inline int renamex_np(const char* from, const char* to, unsigned flags) {
    return tg_darwin_result(tg_darwin_renamex_np(from, to, flags));
}
inline int mkdirat(int dir, const char* path, unsigned short mode) {
    return tg_darwin_result(tg_darwin_mkdirat(tg_darwin_dir(dir), path, mode));
}
inline int clonefileat(int src, const char* path, int dst, const char* target, unsigned flags) {
    return tg_darwin_result(tg_darwin_clonefileat(tg_darwin_dir(src), path, tg_darwin_dir(dst), target, flags));
}
