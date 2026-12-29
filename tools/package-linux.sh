#!/bin/sh
# Run from the checkout root on Linux after make bootstrap, or pass FTLC=g++.
set -eu
case "$(uname -s)-$(uname -m)" in
    Linux-aarch64|Linux-arm64) arch=arm64 ;;
    Linux-x86_64) arch=x86_64 ;;
    *) echo 'A native Linux arm64 or x86_64 build environment is required.' >&2; exit 1 ;;
esac
build=${BUILD:-build}
toolchain=${TOOLCHAIN:-$build/toolchain}
compiler=${FTLC:-}
if test -z "$compiler"; then
    compiler=$toolchain/ftlc
    if ! test -x "$compiler"; then compiler=ftlc; fi
    if ! "$compiler" --version >/dev/null 2>&1; then
        if test "$arch" = arm64 || test "${ENGINE:-}" = ftlc; then
            echo 'Run make bootstrap first or specify FTLC explicitly.' >&2
            exit 1
        fi
        echo 'FTLC unavailable on this x86_64 host. Using g++.' >&2
        compiler=g++
    fi
fi
out="$build/linux-$arch"
make -j2 BUILD="$out" TOOLCHAIN="$toolchain" FTLC="$compiler"
"$out/tgit" --version
"$out/tachyon-io" read /usr/bin/git --version
sh tools/package-release.sh "$out" "Linux-$arch" "$build"
