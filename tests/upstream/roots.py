#!/usr/bin/env python3
"""Exercise Git v2.54.0's two opt-in root filesystem and sudo tests.

Run with python3 tests/upstream/roots.py --output benchmarks/root-results.json.
Requires the tests/upstream/Dockerfile image already built. Every invocation
gets a fresh offline container with no host directories or volumes mounted.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess

IMAGE = "tachyongit-upstream:v254-arm64"
SCRIPTS = {
    "t0034-root-safe-directory.sh": "e042af06fdbaab6e5e1b60442391c524d881c2fe91025158ee17b987b6df5295",
    "t1509-root-work-tree.sh": "980ec342f370ab52e8f9cd383d5b54dddb7dad508f572abeb462cf065065eded",
}
BINARIES = {"stock": "/opt/git/bin/git", "client": "/client/build/git"}

# The setup below is sent directly to Docker as an argument. Never run it on
# the host. Both unmodified upstream tests explicitly refuse to run as uid 0.
SETUP = r"""
set -eu
test -e /.dockerenv
test "$(uname -m)" = aarch64
test "$(id -u)" = 0
cd /upstream/t
printf '%s  %s\n' "$2" "$1" | sha256sum --check --status -
test "$(/opt/git/bin/git --version)" = "git version 2.54.0"
ln -sfn /opt/git/bin/git /usr/bin/git
ln -s "$3" /usr/local/bin/git
test /usr/local/bin/git -ef "$3"
test /usr/bin/git -ef /opt/git/bin/git
mkdir /tmp/git-exec
for entry in /opt/git/libexec/git-core/*; do
    test "${entry##*/}" = git || ln -s "$entry" /tmp/git-exec/
done
ln -s "$3" /tmp/git-exec/git
sha256sum "$3"
case "$1" in
    t1509-root-work-tree.sh)
        # Only this container needs an unprivileged user with a writable /.
        chgrp ubuntu /
        chmod g+w /
        export IKNOWWHATIAMDOING=YES
        ;;
    t0034-root-safe-directory.sh)
        # sudo cannot execute a shell builtin directly on Ubuntu. Expose the
        # actual POSIX command builtin so 'sudo command -v git' resolves PATH.
        printf '%s\n' '#!/bin/sh' 'command "$@"' >/usr/local/bin/command
        chmod 755 /usr/local/bin/command
        cat >/etc/sudoers.d/git-test <<'EOF'
ubuntu ALL=(root) NOPASSWD: /usr/bin/id -u, /usr/local/bin/command -v git, /usr/local/bin/git status, /usr/local/bin/git init root/p, /usr/bin/mkdir -p root/p, /usr/bin/rm -rf root, /bin/sh -c *
EOF
        chmod 440 /etc/sudoers.d/git-test
        visudo -cq
        export GIT_TEST_ALLOW_SUDO=YES
        ;;
    *) exit 2 ;;
esac
exec runuser -u ubuntu -- env PATH="/usr/local/bin:/opt/git/bin:/usr/bin:/bin" \
    GIT_TEST_INSTALLED=/usr/local/bin GIT_TEST_EXEC_PATH=/tmp/git-exec \
    TACHYON_GIT=/opt/git/bin/git LC_ALL=C sh "./$1"
"""


def run(binary, script, digest):
    proc = subprocess.run(["docker", "run", "--rm", "--pull=never", "--network", "none",
                           "--platform", "linux/arm64", "--user", "root", IMAGE,
                           "/bin/sh", "-ec", SETUP, "setup", script, digest, binary],
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=120)
    lines = proc.stdout.splitlines()
    checksum = re.search(r"^([0-9a-f]{64})  " + re.escape(binary) + "$", proc.stdout, re.M)
    plans = re.findall(r"^1\.\.(\d+)\b(.*)", proc.stdout, re.M)
    cases = [line for line in lines if re.match(r"^(?:not )?ok [0-9]+\b", line)]
    if not checksum or len(plans) != 1 or int(plans[0][0]) != len(cases):
        raise RuntimeError(f"{script} returned incomplete output\n{proc.stdout}")
    failed = sum(line.startswith("not ok") for line in cases)
    skipped = sum("# skip" in line.lower() for line in cases)
    if not cases or failed or skipped or proc.returncode:
        print(proc.stdout)
    return dict(script=script, binary_sha256=checksum[1], exit_code=proc.returncode,
                passed=len(cases)-failed-skipped, failed=failed, skipped=skipped,
                suite_skip=plans[0][1].strip() or None, tap=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = dict(upstream="git v2.54.0", platform="Linux ARM64", image=IMAGE,
                  isolation="Fresh docker run --rm --network none per test and binary. No host mounts.",
                  setup="Both tests run as ubuntu. t1509 gets group write access to the container "
                        "root directory. t0034 gets sudo for its test commands and an executable "
                        "adapter for the shell command builtin. /usr/bin/git points at stock 2.54.0.",
                  script_sha256=SCRIPTS)
    success = True
    for name, binary in BINARIES.items():
        tests = []
        for script, digest in SCRIPTS.items():
            row = run(binary, script, digest)
            print(name, script, row["passed"], "passed,", row["failed"], "failed,", row["skipped"], "skipped")
            success &= bool(row["passed"] and not (row["exit_code"] or row["skipped"] or row["failed"]))
            tests.append(row)
        report[name] = dict(binary=binary, scripts=tests)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
