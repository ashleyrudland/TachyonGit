#!/usr/bin/env python3
"""Offline streaming regression. Run python3 -B tests/ftlc_stream.py build/tachyon-io."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time


def git(directory, *args, data=b""):
    return subprocess.check_output(["/usr/bin/git", "-C", directory, *args], input=data)


def wait_until(condition):
    deadline = time.monotonic() + 10
    while not condition():
        if time.monotonic() >= deadline:
            raise RuntimeError("checkout did not progress during fetch")
        time.sleep(0.01)


def delayed_fetch():
    _, _, _, stage, _, pin = sys.argv
    dest = Path(stage)

    def install(name):
        git(dest, "index-pack", "--stdin", data=Path(name).read_bytes())

    install("metadata")
    install("early")
    wait_until((dest / ".git/index").exists)
    # Give a faulty checkout time to cache absent rules. A clean status alone
    # would not detect that the checkout wrote incorrect line endings.
    time.sleep(0.1)
    early = dest / "nested/early.txt"
    assert not early.exists()
    install("attributes")
    wait_until(lambda: early.exists() and early.read_bytes() == b"first\r\n")
    # The last pack cannot arrive until a converted file is visible.
    if os.getenv("FAIL_LATE"):
        Path("failed-after-write").touch()
        sys.exit(1)
    install("last")
    print(f"{pin} pinned\n{pin} shallow")


def exercise(publisher, benchmarks):
    stream = runpy.run_path(str(benchmarks / "ftlc-checkout/stream.py"))["stream"]
    inspect = runpy.run_path(str(benchmarks / "actions_trial.py"))["inspect"]
    src = Path("origin")
    src.mkdir()
    git(src, "init", "-q")
    (src / "nested").mkdir()
    (src / "nested/.gitattributes").write_bytes(b"*.txt text eol=crlf\n")
    (src / "nested/early.txt").write_bytes(b"first\n")
    (src / "same\tblob").write_bytes(b"first\n")
    (src / "last").write_bytes(b"last\n")
    (src / "link").symlink_to("last")
    git(src, "-c", "core.safecrlf=false", "add", ".")
    git(src, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",module")
    git(src, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    pin = git(src, "rev-parse", "HEAD").decode().strip()
    groups = {"metadata": ["--filter=blob:none", "--no-object-names", "--objects", pin],
              "early": [":nested/early.txt"], "attributes": [":nested/.gitattributes"], "last": [":link", ":last"]}
    for name, args in groups.items():
        ids = git(src, "rev-list" if name == "metadata" else "rev-parse", *args)
        Path(name).write_bytes(git(src, "pack-objects", "--stdout", data=ids))

    # Replace only transport. Publication still goes through the actual binary.
    helper = Path("tachyon-io")
    helper.write_text('#!/bin/sh\nif test "$1" = publish; then exec "$PUBLISH" "$@"; fi\n'
                      'exec "$PYTHON" -I "$FIXTURE" "$@"\n')
    helper.chmod(0o700)
    env = dict(os.environ, PUBLISH=str(publisher), PYTHON=sys.executable,
               FIXTURE=str(benchmarks.parent / "tests/ftlc_stream.py"))
    target = (Path("tgit"), "https://github.com/fixture/sample", pin)
    try:
        stream(*target, dict(env, FAIL_LATE="1"))
    except RuntimeError:
        assert Path("failed-after-write").exists()
        assert not os.path.lexists("trial") and not list(Path.cwd().glob(".stream-*"))
    else:
        raise AssertionError("published a partial checkout")
    profile = stream(*target, env)
    assert profile["overlap"] > 0
    dest = Path("trial")
    assert (dest / "nested/early.txt").read_bytes() == b"first\r\n"
    assert (dest / "same\tblob").read_bytes() == b"first\n"
    assert (dest / "module").is_dir() and os.readlink(dest / "link") == "last"
    assert git(dest, "ls-files", "-s", "-z") == git(src, "ls-files", "-s", "-z")
    inspect(dest, "fixture/sample", pin)
    print("Streaming checkout passed delayed attributes, overlapping writes, rollback and offline fsck.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["fetch-pin"]:
        delayed_fetch()
    else:
        previous = Path.cwd()
        publisher = Path(sys.argv[1] if len(sys.argv) > 1 else "build/tachyon-io").resolve(strict=True)
        benchmarks = Path(__file__).resolve().parents[1] / "benchmarks"
        with tempfile.TemporaryDirectory() as scratch:
            try:
                os.chdir(scratch)
                os.environ.clear()
                os.environ.update(PATH="/usr/bin:/bin", HOME=scratch, GIT_CONFIG_NOSYSTEM="1",
                                  GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
                exercise(publisher, benchmarks)
            finally:
                os.chdir(previous)
