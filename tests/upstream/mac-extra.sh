#!/bin/sh
# Run serially to avoid overlapping the two huge-commit workloads.
set -eu
upstream=$(cd "$1" && pwd -P)
out=$2
candidate="$PWD/build/git"
test -x "$candidate"
mkdir -p "$out"
out=$(cd "$out" && pwd -P)
cd "$upstream/t"
status=0
for label in ${MAC_SUITES:-nfc ignorecase monitor huge t5613 t5615 t5618 t5620 t5608}
do
    case "$label" in
        nfc) suite=t3910-mac-os-precompose.sh ;;
        ignorecase) suite=t6419-merge-ignorecase.sh ;;
        monitor) suite=t7527-builtin-fsmonitor.sh ;;
        huge) suite=t4205-log-pretty-formats.sh ;;
        t5613) suite=t5613-info-alternate.sh ;;
        t5615) suite=t5615-alternate-env.sh ;;
        t5618) suite=t5618-alternate-refs.sh ;;
        t5620) suite=t5620-backfill.sh ;;
        t5608) suite=t5608-clone-2gb.sh ;;
        *) exit 2 ;;
    esac
    for mode in candidate stock
    do
        d="$out/$label-$mode"
        mkdir -p "$d/home"
        if test "$mode" = candidate; then binary=$candidate; else binary=/usr/bin/git; fi
        ln -s "$binary" "$d/git"
        # Keep UNIX domain socket paths below macOS's limit in t7527.
        set --
        if test "$label" = monitor; then
            scratch=$(mktemp -d /private/tmp/m.XXXXXX)
            set -- "--root=$scratch"
        fi
        env -i LC_ALL=C PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="$d" HOME="$d/home" \
            XDG_CONFIG_HOME="$d/home/config" GIT_TEST_LONG=1 GIT_TEST_INSTALLED="$d" \
            GIT_TEST_CLONE_2GB=true \
            TEST_OUTPUT_DIRECTORY="$d" /bin/sh "./$suite" --no-chain-lint "$@" >"$d/$label.tap" 2>&1 || status=1
        if test "$label" = monitor; then rmdir "$scratch" 2>/dev/null || true; fi
        echo "$suite $mode"
        tail -3 "$d/$label.tap"
    done
done
exit "$status"
