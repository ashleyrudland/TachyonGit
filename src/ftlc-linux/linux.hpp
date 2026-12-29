#pragma once
#if !defined(__linux__) || !defined(__FTLC__)
#error "These syscall bindings require FTLC on Linux"
#endif
#include <unistd.h>

// FTLC 0.5.2 doesn't provide linux/fs.h or the mkdirat wrapper.
#if defined(__aarch64__)
#define SYS_renameat2 276
constexpr long tg_mkdirat = 34;
#elif defined(__x86_64__)
#define SYS_renameat2 316
constexpr long tg_mkdirat = 258;
#else
#error "Unsupported Linux syscall ABI"
#endif
constexpr unsigned RENAME_NOREPLACE = 1;
inline int mkdirat(int dir, const char* path, unsigned mode) {
    return static_cast<int>(syscall(tg_mkdirat, static_cast<long>(dir), path, static_cast<long>(mode)));
}
