#!/bin/sh
# FTLC on Linux needs C sources. Use the upstream release with its published hash.
set -eu
target=${1:?directory for zlib sources}
version=1.4
hash=02dd159783677a749c04adbdd02b55b8a2bcc7e054f51b76b549199a916ad584
mkdir -p "$target"
tmp=$(mktemp -d "$target/.zlib.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
archive=zlib-$version.tar.gz
curl -qfsSL --proto '=https' --proto-redir '=https' --retry 2 \
    "https://github.com/madler/zlib/releases/download/v$version/$archive" -o "$tmp/$archive"
printf '%s  %s\n' "$hash" "$tmp/$archive" | sha256sum -c -
tar -xzf "$tmp/$archive" -C "$tmp"
mkdir -p "$target/zlib-$version"
cp "$tmp/zlib-$version/"*.c "$tmp/zlib-$version/"*.h "$tmp/zlib-$version/LICENSE" "$target/zlib-$version/"
