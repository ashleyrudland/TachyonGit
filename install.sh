#!/bin/sh
# Install the public v0.3.0 release without changing shell profiles or system Git.
#   curl -fsSL https://raw.githubusercontent.com/ashleyrudland/TachyonGit/v0.3.0/install.sh | sh
# Append -s -- --git to sh to also add a Git-compatible link in the same bin.
set -eu

die() { printf 'TachyonGit installer: %s\n' "$*" >&2; exit 1; }

fetch() {
    if [ -n "${TACHYON_RELEASE_DIR:-}" ]; then
        cp "$TACHYON_RELEASE_DIR/$1" "$tmp/$1"
    else
        curl -q --fail --silent --show-error --location --retry 2 \
            --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 180 \
            --output "$tmp/$1" "$url/$1"
    fi
}

exists() { [ -e "$1" ] || [ -L "$1" ]; }

main() {
    version=v0.3.0
    url=https://github.com/ashleyrudland/TachyonGit/releases/download/$version
    prefix=${HOME:?HOME is required}/.local
    shim=no
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --git) shim=yes ;;
            --prefix) [ "$#" -ge 2 ] || die 'missing --prefix directory'
                      prefix=$2; shift ;;
            -h|--help)
                echo 'Usage: sh install.sh [--prefix /absolute/path] [--git]'
                echo 'Installs tgit in ~/.local/bin by default. --git also adds a git symlink.'
                echo 'Set TACHYON_RELEASE_DIR to install from local archives and checksums.'
                return ;;
            *) die "unknown option $1" ;;
        esac
        shift
    done
    case "$prefix" in /*) ;; *) die '--prefix must be an absolute path' ;; esac
    case "$(uname -s)-$(uname -m)" in
        Darwin-arm64|Darwin-x86_64) platform=macOS-universal ;;
        Linux-aarch64|Linux-arm64) platform=Linux-arm64 ;;
        Linux-x86_64) platform=Linux-x86_64 ;;
        *) die 'supported platforms are macOS and Linux on arm64 and x86_64' ;;
    esac
    archive=TachyonGit-$platform.tar.gz
    bin=$prefix/bin
    store=$prefix/lib/tachyongit
    git=${TACHYON_GIT:-/usr/bin/git}
    case "$git" in /*) ;; *) die 'TACHYON_GIT must be an absolute path' ;; esac
    [ -x "$git" ] || die "install Git first or set TACHYON_GIT to its absolute path"
    if exists "$bin/tgit"; then
        [ -L "$bin/tgit" ] && [ ! -d "$bin/tgit" ] || die "refusing to replace $bin/tgit"
        case "$(readlink "$bin/tgit")" in
            "$store"/v*/tachyon) ;;
            *) die "refusing to replace $bin/tgit" ;;
        esac
    fi
    if [ "$shim" = yes ] && exists "$bin/git"; then
        [ -L "$bin/git" ] && [ "$(readlink "$bin/git")" = tgit ] || die "refusing to replace $bin/git"
    fi

    tmp=$(mktemp -d "${TMPDIR:-/tmp}/tachyon-install.XXXXXXXX")
    stage=
    trap 'rm -rf "$tmp"; if [ -n "$stage" ]; then rm -rf "$stage"; fi' EXIT
    trap 'exit 1' INT TERM HUP
    fetch "$archive.sha256"
    fetch "$archive"
    if command -v sha256sum >/dev/null 2>&1; then
        digest=$(sha256sum < "$tmp/$archive")
    elif command -v shasum >/dev/null 2>&1; then
        digest=$(shasum -a 256 < "$tmp/$archive")
    else
        die 'sha256sum or shasum is required'
    fi
    digest=${digest%% *}
    [ "${#digest}" = 64 ] && [ "$(cat "$tmp/$archive.sha256")" = "$digest  $archive" ] ||
        die "SHA-256 verification failed for $archive"

    # Stream individual members to files we own. Do not unpack archive paths,
    # permissions or symlinks into the user's home directory.
    mkdir -p "$bin" "$store"
    stage=$(mktemp -d "$store/.install.XXXXXXXX")
    release=$store/$version-$digest
    for name in tachyon tachyon-io START.txt SHA1DC-LICENSE.txt; do
        tar -xOzf "$tmp/$archive" "TachyonGit/$name" > "$stage/$name"
        [ -s "$stage/$name" ] || die "empty release member $name"
    done
    chmod 755 "$stage/tachyon" "$stage/tachyon-io"
    "$stage/tachyon" --version >/dev/null || die 'could not run tgit and the installed Git'
    "$stage/tachyon-io" read "$git" --version >/dev/null || die 'check your OS and runtime libraries'
    if exists "$release"; then
        [ -d "$release" ] && [ ! -L "$release" ] || die "unexpected $release"
        for name in tachyon tachyon-io START.txt SHA1DC-LICENSE.txt; do
            if [ ! -f "$release/$name" ] || [ -L "$release/$name" ] ||
               ! cmp -s "$stage/$name" "$release/$name"; then
                die "modified file $release/$name"
            fi
        done
        # Restore only the owner's execute permission, after all content checks.
        for name in tachyon tachyon-io; do
            [ -x "$release/$name" ] || chmod u+x "$release/$name"
            [ -x "$release/$name" ] || die "cannot execute $release/$name"
        done
    else
        mv "$stage" "$release"
        stage=
    fi
    if [ -L "$bin/tgit" ]; then
        ln -s "$release/tachyon" "$tmp/tgit"
        mv -f "$tmp/tgit" "$bin/tgit"
    else
        ln -s "$release/tachyon" "$bin/tgit"
    fi
    if [ "$shim" = yes ] && [ ! -L "$bin/git" ]; then ln -s tgit "$bin/git"; fi
    printf 'Installed TachyonGit %s at %s/tgit\n' "$version" "$bin"
    if [ "$shim" = yes ]; then printf 'Git shim installed at %s/git\n' "$bin"; fi
    case ":${PATH:-}:" in
        *":$bin:"*) ;;
        *) printf 'Add %s to the front of your PATH to use it by name.\n' "$bin" ;;
    esac
    echo 'Try tgit clone --depth=1 <url> for a snapshot or tgit clone <url> for full history.'
}

# Keep all work behind the final call when this file is piped to sh.
main "$@"
