#!/bin/sh
# Shared archive format for the platform build scripts and offline tests.
set -eu
umask 022
binaries=${1:?directory containing tachyon and tachyon-io}
platform=${2:?platform name}
out=${3:-build}
archive=TachyonGit-$platform.tar.gz
mkdir -p "$out"
tmp=$(mktemp -d "$out/.package.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
dest=$tmp/TachyonGit
mkdir -p "$dest/fast"
install -m 755 "$binaries/tachyon" "$binaries/tachyon-io" "$dest/"
ln -s tachyon "$dest/git"
ln -s tachyon "$dest/tgit"
install -m 755 tools/quick-git "$dest/fast/git"
install -m 644 third_party/sha1dc/LICENSE.txt "$dest/SHA1DC-LICENSE.txt"
{
    case "$platform" in
        macOS-universal)
            echo 'TachyonGit for macOS 14 or newer. Ad-hoc signed, without Apple notarization.' ;;
        Linux-*)
            if test "${ENGINE:-}" = ftlc; then
                echo 'Static Linux FTLC build. Requires Git and /usr/bin/curl for HTTPS.'
                echo 'Includes zlib 1.4 by Jean-loup Gailly and Mark Adler.'
            else
                echo 'TachyonGit for Linux. Requires compatible glibc, libstdc++, libcurl, zlib and OpenSSL 3.'
            fi ;;
        *) echo 'Unexpected release platform' >&2; exit 1 ;;
    esac
    cat <<'TEXT'

Keep tachyon and tachyon-io together. Install Git at /usr/bin/git or set
TACHYON_GIT to an absolute path to a different Git executable.

From this directory, try

    ./tgit --version
    ./tgit clone --depth=1 https://github.com/git/git.git my-repo
    ./tgit -C my-repo status

Eligible depth-one GitHub clones now write files as pack data arrives.
No extra flags are required. The destination appears after verification.
Set TACHYON_PACKETS=0 to wait for complete packs before indexing, or
TACHYON_FUSED=0 to run checkout separately.

Without --depth=1, ./tgit clone and ./git clone wait for full history by
default. To start working while history downloads, try

    TACHYON_WORKTREE_FIRST=parallel ./tgit clone https://github.com/git/git.git quick-repo
    ./tgit -C quick-repo log -1

The optional ./fast/git launcher enables the same parallel mode. Other Git
clients see a shallow checkout until history finishes. The log command
above waits for completion. This mode can use extra data and disk space.

Use TACHYON_TRACE=1 for execution details or TACHYON_DISABLE=1 to pass
everything to Git. Commands outside the native subset use installed Git.
The archive includes the MIT-licensed SHA1DC library.
TEXT
} > "$dest/START.txt"
# Keep local account names, extended attributes and other build-host metadata
# out of the archive. The checksum is relative to the downloaded filename.
case "$(uname -s)" in
    Darwin) COPYFILE_DISABLE=1 tar --uid 0 --gid 0 --uname root --gname root \
                -czf "$tmp/$archive" -C "$tmp" TachyonGit ;;
    Linux) tar --owner=0 --group=0 --numeric-owner -czf "$tmp/$archive" -C "$tmp" TachyonGit ;;
    *) exit 1 ;;
esac
(
    cd "$tmp"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$archive" > "$archive.sha256"
    else
        shasum -a 256 "$archive" > "$archive.sha256"
    fi
)
mv "$tmp/$archive" "$tmp/$archive.sha256" "$out/"
cat "$out/$archive.sha256"
