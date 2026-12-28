#!/usr/bin/env python3
"""Compare the installed CLI with Apple/system Git, entirely offline.

Usage: python3 tests/cli.py build/git
"""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def suite(client, base):
    stock = Path("/usr/bin/git")
    roots = (base / "control", base / "candidate")
    for root in roots:
        (root / "source").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
    env.update(HOME=str(base), XDG_CONFIG_HOME=str(base), GIT_CONFIG_NOSYSTEM="1",
               GIT_ALLOW_PROTOCOL="file", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
               LC_ALL="C", TZ="UTC", GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
               GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid",
               GIT_AUTHOR_DATE="1700000000 +0000", GIT_COMMITTER_DATE="1700000000 +0000")
    count = native = delegated = 0

    def compare(*args, cwd="source", data=b"", code=0, route=None):
        nonlocal count, native, delegated

        def invoke(binary, root, **extra):
            result = subprocess.run([binary, *args], cwd=root / cwd, env={**env, **extra},
                                    input=data, capture_output=True, timeout=30)
            return result.returncode, result.stdout, result.stderr

        expected = invoke(stock, roots[0])
        actual = invoke(client, roots[1])
        if expected[0] != code or actual != expected:
            raise AssertionError((cwd, args, "expected exit", code, "Git", expected, "client", actual))
        if route:  # A second read-only invocation verifies which implementation ran.
            rc, output, diagnostics = invoke(client, roots[1], TACHYON_TRACE="1")
            marker = b"native object reader" if route == "native" else b"delegating read to Git"
            if marker not in diagnostics or (rc, output) != expected[:2]:
                raise AssertionError((args, marker, diagnostics))
            native += route == "native"
            delegated += route == "fallback"
        count += 1
        return actual[1]

    compare("--version", cwd=".")
    compare("init", "-q", "-b", "main")
    odd = "space & $(literal).txt"
    for root in roots:
        repo = root / "source"
        (repo / "sub").mkdir()
        (repo / "sub/data").write_bytes(b"\x00binary\r\n\xff")
        (repo / "link").symlink_to("sub/data")
        (repo / "-dash").write_bytes(b"first\n")
        (repo / odd).write_text("literal\n")
    compare("status", "--porcelain=v2", "-z")
    compare("add", "--", "-dash", odd, "link", "sub")
    compare("diff", "--cached", "--binary")
    compare("commit", "-q", "-F", "-", data=b"first commit\n\nmessage via stdin\n")
    compare("tag", "-a", "v1", "-m", "test")
    compare("commit", "-q", "--allow-empty", "-m", "second commit")
    blob = compare("rev-parse", "HEAD:sub/data", route="fallback").decode().strip()
    compare("hash-object", "--stdin", data=b"\x00binary\r\n\xff")
    compare("cat-file", "--batch", data=b"HEAD\nHEAD:sub/data\nno-such-ref\n", route="fallback")

    def reads():
        for args in [("rev-parse", "HEAD"), ("cat-file", "-p", "HEAD"),
                     ("cat-file", "-s", blob), ("cat-file", "-p", blob),
                     ("cat-file", "-t", "HEAD^{tree}"), ("ls-tree", "HEAD"),
                     ("ls-tree", "-r", "--name-only", "HEAD")]:
            compare(*args, route="native")

    reads()
    compare("checkout", "-q", "-b", "topic/one")
    for root in roots:
        (root / "source" / odd).write_text("changed\n")
        (root / "source" / "tab\tname").touch()
    compare("diff", "--quiet", code=1)
    compare("diff", "--", odd)
    compare("add", "-A")
    compare("commit", "-qm", "literal ; $(false)")
    compare("ls-tree", "-r", "HEAD", route="fallback")
    compare("branch", "--list")
    compare("checkout", "-q", "main")
    compare("repack", "-adq")
    compare("pack-refs", "--all")
    reads()
    compare("-C", "source", "show", "HEAD:sub/data", cwd=".")
    compare("ls-tree", "-r", "-z", "HEAD", route="fallback")
    compare("rev-parse", "--verify", "does-not-exist", code=128, route="fallback")
    compare("cat-file", "-p", "missing", code=128, route="fallback")
    compare("checkout", "missing", code=1)
    compare("status", "--porcelain=v2", "-z")

    # Both processes see the same origin URL. file:// makes --depth effective.
    source = roots[0] / "source"
    for name, flags in [
        ("local copy", ["--no-hardlinks"]), ("bare", ["--bare"]), ("mirror", ["--mirror"]),
        ("branch", ["--single-branch", "-b", "topic/one"]),
        ("short", ["--depth", "1"]), ("empty", ["--no-checkout"]),
        ("custom", ["--no-tags", "--origin", "upstream", "--no-local"]),
    ]:
        url = source.as_uri() if name == "short" else str(source)
        compare("clone", "-q", *flags, url, name, cwd=".")
        compare("for-each-ref", "--format=%(refname) %(objectname)", cwd=name)
        compare("rev-parse", "--is-bare-repository", "--is-shallow-repository", cwd=name)
        if name in ("short", "local copy"):
            depth = compare("rev-list", "--count", "HEAD", cwd=name)
            if depth != (b"1\n" if name == "short" else b"2\n"):
                raise AssertionError((name, depth))
        if name not in ("bare", "mirror"):
            compare("status", "--porcelain=v2", "-bz", cwd=name)
            compare("ls-files", "--stage", "-z", cwd=name)
    compare("clone", "-q", source, "local copy", cwd=".", code=128)
    print(f"{count} CLI comparisons passed, including {native} native reads, "
          f"{delegated} traced read fallbacks and 7 local clone variants.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 tests/cli.py path/to/git")
    with TemporaryDirectory(prefix="tachyon-cli-") as scratch:
        suite(Path(sys.argv[1]).absolute(), Path(scratch).resolve())
