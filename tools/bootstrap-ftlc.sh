#!/bin/sh
# Install only under the build directory. No shell profile or system changes.
set -eu
version=0.5.2
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) target=a64-macos; sum=0d9b0b183e2db3606b60835b9462fc5cc566b37677f717a334eb7def74c72948 ;;
  Linux-aarch64|Linux-arm64) target=a64-linux; sum=1ab717510662efe0815dd2dfb9560ce4d618bd6ea8d0b991e41173537b06cf76 ;;
  Linux-x86_64) target=x64-linux; sum=0b779e236af09099239297fb9249864a127ab9d73753de1ddc483edc7728d576 ;;
  *) echo 'No pinned FTLC build for this OS/CPU. Use make FTLC=c++' >&2; exit 1 ;;
esac
dir=${1:-build/toolchain}
mkdir -p "$dir"
tmp=$(mktemp "$dir/ftlc.XXXXXX")
trap 'rm -f "$tmp"' EXIT
curl --fail --location --silent --show-error --proto '=https' --proto-redir '=https' \
  "https://github.com/rysana-os/ftlc/releases/download/$version/ftlc-$target" -o "$tmp"
if command -v sha256sum >/dev/null; then
  printf '%s  %s\n' "$sum" "$tmp" | sha256sum -c -
else
  printf '%s  %s\n' "$sum" "$tmp" | shasum -a 256 -c -
fi
chmod 755 "$tmp"
mv "$tmp" "$dir/ftlc"
"$dir/ftlc" --version
