#!/bin/sh
# Run from the checkout root on Apple silicon after make bootstrap.
set -eu
test "$(uname -s)-$(uname -m)" = Darwin-arm64 || {
    echo "Build the universal archive on an Apple silicon Mac." >&2
    exit 1
}
export MACOSX_DEPLOYMENT_TARGET=14.0
compiler=${FTLC:-build/toolchain/ftlc}
if ! command -v "$compiler" >/dev/null; then compiler=ftlc; fi
build=${BUILD:-build}
out=$build/macos
dest="$out/TachyonGit"
mkdir -p "$dest"
make -j2 BUILD="$out/arm64" FTLC="$compiler" CC="clang -arch arm64" CXX="clang++ -arch arm64"
make -j2 BUILD="$out/x86_64" FTLC="clang++ -arch x86_64" CC="clang -arch x86_64" CXX="clang++ -arch x86_64"
for binary in tachyon tachyon-io; do
    lipo -create "$out/arm64/$binary" "$out/x86_64/$binary" -output "$dest/$binary"
    codesign --force --sign - "$dest/$binary"
    codesign --verify --all-architectures "$dest/$binary"
    slices=$(lipo -archs "$dest/$binary")
    for arch in arm64 x86_64; do
        case " $slices " in
            *" $arch "*) ;;
            *) echo "Missing $arch in $binary" >&2; exit 1 ;;
        esac
    done
done
sh tools/package-release.sh "$dest" macOS-universal "$build"
