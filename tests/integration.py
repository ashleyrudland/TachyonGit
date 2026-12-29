#!/usr/bin/env python3
"""Exercise the FTLC frontend and real Git wire protocol against a local upload-pack."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

CLIENT = Path(sys.argv[1]).resolve()
GIT = Path("/usr/bin/git")
URL = "https://github.com/fixture/sample.git"


def run(cwd, *cmd, env=None, code=0):
    result = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})},
                            capture_output=True, timeout=40)
    if result.returncode != code:
        raise AssertionError((cmd, result.returncode, result.stdout[:100], result.stderr[-1400:]))
    return result


def git(cwd, *args):
    return run(cwd, GIT, *args).stdout


def fixture(base):
    repo = base / "source"
    git(base, "init", "--quiet", "-b", "feature/default", repo)
    git(repo, "config", "uploadpack.allowFilter", "true")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    (repo / "sub").mkdir()
    (repo / "sub" / "nested").mkdir()
    (repo / "README").write_text("hello\n")
    (repo / "sub/nested/data.txt").write_bytes(b"data\x00")
    (repo / "sub/link").symlink_to("../README")
    (repo / "tool").write_text("example\n")
    (repo / "tool").chmod(0o755)
    for i in range(18):
        (repo / "file with spaces").write_text(f"changed revision {i}\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", f"revision {i}")
        git(repo, "tag", "-a", f"v1.{i}.0", "-m", "version")
        if i == 3:
            git(repo, "branch", "other")
    git(repo, "tag", "lightweight")
    return repo


def clone(base, name, *args, **options):
    dest = base / name
    res = run(base, CLIENT, "clone", "--quiet", *args, URL, dest, env=options)
    assert b"clone complete" in res.stderr and b"delegating to Git" not in res.stderr, res.stderr
    assert git(dest, "remote", "get-url", "origin").strip() == URL.encode()
    assert git(dest, "symbolic-ref", "HEAD") == b"refs/heads/feature/default\n"
    assert git(dest, "rev-parse", "--abbrev-ref", "@{upstream}") == b"origin/feature/default\n"
    assert git(dest, "symbolic-ref", "refs/remotes/origin/HEAD") == b"refs/remotes/origin/feature/default\n"
    assert b"clone: from " in git(dest, "reflog", "-1", "HEAD")
    git(dest, "fsck", "--connectivity-only")
    return dest, res.stderr


def check_clones(base, source):
    head = git(source, "rev-parse", "HEAD")
    for lanes in (1, 2):
        dest, trace = clone(base, f"full {lanes}", TACHYON_LANES=str(lanes), TEST_FULL_ONLY="1")
        assert b"native index" in trace and b"native checkout" in trace, trace
        assert b"packet index" not in trace and b"fused checkout" not in trace, trace
        assert b"verified graph during indexing" in trace, trace
        assert (b"fetching 2 batches" in trace) == (lanes == 2), trace
        assert git(dest, "rev-parse", "HEAD") == head
        assert git(dest, "tag", "--list") == git(source, "tag", "--list")
        assert git(dest, "rev-parse", "origin/other") == git(source, "rev-parse", "other")
        assert git(dest, "ls-files", "-s", "-z") == git(source, "ls-files", "-s", "-z")
        assert not git(dest, "status", "--porcelain")
        git(dest, "fsck", "--full")
        pack = next((dest / ".git/objects/pack").glob("*.pack"))
        native = dest.parent / f"native-{lanes}.idx"
        reference = dest.parent / f"stock-{lanes}.idx"
        indexed = run(dest, CLIENT, "index-pack", "--no-rev-index", "-o", native, pack)
        assert b"native index-pack" in indexed.stderr
        assert indexed.stdout == git(dest, "index-pack", "--no-rev-index", "-o", reference, pack)
        assert native.read_bytes() == reference.read_bytes()
        for args in [("ls-tree", "-r", "--name-only", "HEAD"), ("cat-file", "-p", "HEAD"),
                     ("rev-parse", "HEAD"), ("cat-file", "-t", "HEAD^{tree}")]:
            r = run(dest, CLIENT, *args)
            assert b"native object reader" in r.stderr and r.stdout == git(dest, *args), r.stderr

    for options in [("--branch", "other"), ("--single-branch", "-b", "other"),
                    ("--depth=1", "--branch=other"), ("--no-tags",), ("--depth=1", "--no-tags")]:
        dest = base / ("selected " + " ".join(options))
        stock = base / ("reference " + " ".join(options))
        result = run(base, CLIENT, "clone", "-q", *options, URL, dest)
        assert b"clone complete" in result.stderr, result.stderr
        git(base, "clone", "-q", *options, source.as_uri(), stock)
        for cmd in [("for-each-ref", "--format=%(objectname) %(refname) %(symref)"),
                    ("config", "--get", "remote.origin.fetch"), ("rev-parse", "HEAD"),
                    ("ls-files", "-s", "-z"), ("symbolic-ref", "HEAD")]:
            assert git(stock, *cmd) == git(dest, *cmd), (options, cmd)
        if "--no-tags" in options:
            assert git(dest, "config", "remote.origin.tagOpt") == b"--no-tags\n"
        git(dest, "fsck", "--full")
    shallow, trace = clone(base, "short", "--depth", "1", TACHYON_LANES="3")
    assert b"fetching 3 batches" in trace, trace
    assert b"packet index" in trace and b"fused checkout" in trace, trace
    assert git(shallow, "rev-list", "--count", "HEAD") == b"1\n"
    assert git(shallow, "tag", "--list").splitlines() == [b"lightweight", b"v1.17.0"]
    assert git(shallow, "ls-files", "-s", "-z") == git(source, "ls-files", "-s", "-z")
    assert not git(shallow, "status", "--porcelain")
    sparse, trace = clone(base, "sparse", "--sparse", "--depth=1", "--filter=tree:0")
    assert b"packet index" not in trace and b"fused checkout" not in trace, trace
    assert not (sparse / "sub").exists()
    assert (sparse / "README").read_bytes() == b"hello\n"
    assert git(sparse, "ls-files", "-s", "-z") == git(source, "ls-files", "-s", "-z")
    assert not git(sparse, "status", "--porcelain")
    projected, trace = clone(base, "projected", "--depth=1", "--filter=tree:0", "-n",
                             TACHYON_PREFETCH="sub/nested/data.txt")
    assert b"prefetched file" in trace
    assert not (projected / ".git/index").exists()
    assert git(projected, "show", "HEAD:sub/nested/data.txt") == b"data\x00"
    assert b"?"+git(source, "rev-parse", "HEAD:README").strip() in git(
        projected, "rev-list", "--objects", "--missing=print", "HEAD")
    lazy, _ = clone(base, "on demand", "--depth=1", "--filter=tree:0", "-n")
    assert len(list((lazy / ".git/objects/pack").glob("*.pack"))) == 1
    del os.environ["GIT_NO_LAZY_FETCH"]
    try:
        output = run(base, CLIENT, "-C", lazy, "show", "HEAD:sub/nested/data.txt")
        assert output.stdout == b"data\x00" and b"prefetched file" in output.stderr, output.stderr
        again = run(lazy, CLIENT, "show", "HEAD:sub/nested/data.txt")
        assert output.stdout == again.stdout
    finally:
        os.environ["GIT_NO_LAZY_FETCH"] = "1"
    assert len(list((lazy / ".git/objects/pack").glob("*.pack"))) == 5
    git(lazy, "fsck", "--connectivity-only")
    via_git, trace = clone(base, "plumbing", "--depth=1", TACHYON_LANES="1",
                           TACHYON_GIT_INDEX="1", TACHYON_GIT_CHECKOUT="1")
    assert b"native index" not in trace and not git(via_git, "status", "--porcelain")
    print("Full, sharded, shallow, sparse, projected and Git-indexed clone transactions passed.")


def check_pinned(base, source):
    # A non-tip commit with an annotated tag must produce no refs at all.
    pin = git(source, "rev-parse", "HEAD~4").decode().strip()
    opts = ("--depth=1", "--no-tags")
    for name, extra, lanes in [("direct", (), "1"), ("parallel", (), "4"),
                               ("read-tree", (), "2"), ("detached", ("--no-checkout",), "1")]:
        dest = base / f"pinned {name}"
        env = dict(TACHYON_ACTION_SHA=pin, TEST_PIN_WANT=pin, TACHYON_LANES=lanes)
        if name == "read-tree":
            env.update(TACHYON_GIT_INDEX="1", TACHYON_GIT_CHECKOUT="1")
        result = run(base, CLIENT, "clone", "-q", *opts, *extra, URL, dest, env=env)
        assert b"fetching pinned commit" in result.stderr and b"clone complete" in result.stderr
        assert (b"packet index" in result.stderr) == (name == "parallel"), result.stderr
        assert (b"fused checkout" in result.stderr) == (name == "parallel"), result.stderr
        assert git(dest, "rev-parse", "HEAD").decode().strip() == pin
        assert git(dest, "rev-list", "--count", "HEAD") == b"1\n"
        assert git(dest, "rev-parse", "--is-shallow-repository") == b"true\n"
        assert git(dest, "remote", "get-url", "origin").strip() == URL.encode()
        assert not git(dest, "for-each-ref")
        run(dest, GIT, "symbolic-ref", "-q", "HEAD", code=1)
        git(dest, "fsck", "--full")
        if extra:
            assert not (dest / ".git/index").exists() and list(dest.iterdir()) == [dest / ".git"]
        else:
            assert git(dest, "write-tree") == git(source, "rev-parse", pin + "^{tree}")
            assert not git(dest, "status", "--porcelain")
            assert (dest / "file with spaces").read_bytes() == b"changed revision 13\n"
            assert (b"native checkout" in result.stderr) == (name == "direct"), result.stderr

    recovery = base / "interrupted pack"
    env = dict(TACHYON_ACTION_SHA=pin, TEST_PIN_WANT=pin, TACHYON_LANES="4", TEST_INTERRUPT_PACK="once")
    result = run(base, CLIENT, "clone", "-q", *opts, URL, recovery, env=env)
    assert result.stderr.count(b"retrying interrupted pack") == 1
    assert git(recovery, "rev-parse", "HEAD").decode().strip() == pin
    git(recovery, "fsck", "--full")
    failed = base / "repeated interruption"
    env.update(TEST_INTERRUPT_PACK="always", TACHYON_LANES="2")
    result = run(base, CLIENT, "clone", "-q", *opts, URL, failed, env=env, code=1)
    assert b"retrying interrupted pack" in result.stderr and not failed.exists()
    assert not list(base.glob(".tachyon-*"))

    blob = git(source, "rev-parse", "HEAD:README").decode().strip()
    tag = git(source, "rev-parse", "v1.13.0").decode().strip()
    tip = git(source, "rev-parse", "HEAD").decode().strip()
    failed = base / "failed-pin"
    invalid = [(bad, opts, URL, {}) for bad in ("", pin[:12], "A"*40, "0"*40, "a"*40, blob, tag)]
    invalid += [(pin, args, URL, {}) for args in [(), ("--no-tags",), ("--depth=1",),
                (*opts, "--branch=other"), (*opts, "--sparse"), (*opts, "--filter=tree:0")]]
    invalid += [(pin, opts, URL, {"TEST_PIN_WANT": pin, "TEST_SWAP_WANT": tip}),
                (pin, opts, URL, {"TEST_BAD_PACKET": "1"}), (pin, opts, URL, {"TACHYON_DISABLE": "1"}),
                (pin, opts, URL[:-4], {}), (pin, opts, URL.replace("github.com", "example.invalid"), {})]
    for bad, args, url, extra in invalid:
        result = run(base, CLIENT, "clone", *args, url, failed, code=1,
                     env=dict(TACHYON_ACTION_SHA=bad, TACHYON_LANES="1", **extra))
        assert b"delegating to Git" not in result.stderr and not failed.exists()
        assert not list(base.glob(".tachyon-*"))
    run(base, CLIENT, "clone", *opts, URL, code=1, env={"TACHYON_ACTION_SHA": pin})
    run(base, CLIENT, "clone", *opts, URL, source, code=1, env={"TACHYON_ACTION_SHA": pin})
    assert not (base / "sample").exists() and not git(source, "status", "--porcelain")
    # A successful checkout command alone must not allow publication. Change
    # the tree just before verification, then repeat with the change staged.
    dirty = base / "dirty"
    dirty.write_text('#!/bin/sh\nif test "$1" = -C && test "$3" = status; then\n'
                     '  echo changed > "$2/README"\n'
                     '  if test "$TEST_STAGE" = 1; then /usr/bin/git -C "$2" add README; fi\n'
                     'fi\nexec "$TEST_GUARD" "$@"\n')
    dirty.chmod(0o755)
    for stage in ("0", "1"):
        res = run(base, CLIENT, "clone", *opts, URL, failed, code=1,
                  env=dict(TACHYON_ACTION_SHA=pin, TACHYON_GIT=str(dirty), TEST_STAGE=stage,
                           TEST_GUARD=os.environ["TACHYON_GIT"], TACHYON_LANES="1"))
        assert b"pinned checkout did not match its tree" in res.stderr and not failed.exists()
    print("Pinned direct, sharded, Git plumbing and no-checkout paths and fail-closed cases passed.")


def check_history(base, source):
    def objects(repo):
        return set(git(repo, "rev-list", "--all", "--objects", "--no-object-names").splitlines())

    # Add unmerged history, tags on maintenance releases, prerelease suffixes,
    # two aliases of one commit and a tag referencing a blob.
    git(source, "checkout", "-q", "other")
    (source / "fork").write_text("side branch only\n")
    git(source, "add", "fork")
    git(source, "commit", "-qm", "fork")
    git(source, "tag", "-a", "v1.2.0-rc1", "-m", "rc")
    git(source, "tag", "v1.2.1")
    git(source, "tag", "v1.2.2")
    git(source, "tag", "asset", "HEAD:fork")
    git(source, "checkout", "-q", "feature/default")
    expected = objects(source)
    for label, opts in [("branched", {}), ("thin", {"TACHYON_HISTORY": "thin"}),
                        ("force-check", {"TACHYON_GIT_VERIFY": "1"}),
                        ("thin-git", {"TACHYON_HISTORY": "thin", "TACHYON_GIT_INDEX": "1"})]:
        dest, trace = clone(base, label, TEST_FULL_ONLY="1", TACHYON_LANES="2", **opts)
        assert b"fetching 2 batches" in trace, trace
        if label in ("force-check", "thin-git"):
            assert b"verified graph during indexing" not in trace
        if label == "thin-git":
            assert b"resolving external deltas" in trace
        assert objects(dest) == expected
        assert git(dest, "tag") == git(source, "tag")
        assert not (dest / ".git/shallow").exists()
        assert not list((dest / ".git/objects/pack").glob("*.promisor"))
        git(dest, "fsck", "--full")

    # The worker expecting an external base must also terminate if the
    # predecessor fails. Keep the retry offline.
    fail = run(base, CLIENT, "clone", URL, "no-base", code=97,
               env={"TEST_FAIL_BASE": "1", "TACHYON_HISTORY": "thin",
                    "TACHYON_GIT_INDEX": "1"})
    assert b"failed first range" in fail.stderr and b"clone complete" not in fail.stderr
    assert not (base / "no-base").exists() and not list(base.glob(".tachyon-*"))
    print("Branched history, thin bases, full reachability and failed ranges passed.")


def check_parallel_cleanup(base):
    # Hold checkout open until Git rejects the ref update or the parent is
    # cancelled. A marker from each child proves both workers actually ran.
    client = base / "tachyon"
    shutil.copy2(CLIENT, client)
    helper = base / "tachyon-io"
    helper.write_text("""#!/bin/sh
if test "$1" = checkout; then
    echo $$ > "$HOME/checkout.pid"
    exec sleep 30
fi
exec "$TEST_HELPER" "$@"
""")
    helper.chmod(0o755)
    guard = base / "hold-refs"
    guard.write_text("""#!/bin/sh
if test "$1" = -C && test "$3" = update-ref; then
    until test -s "$HOME/checkout.pid"; do sleep 0.02; done
    echo $$ > "$HOME/refs.pid"
    if test "$TEST_STOP" = 1; then exec sleep 30; fi
    exit 1
fi
exec "$TEST_GUARD" "$@"
""")
    guard.chmod(0o755)
    markers = [base / "checkout.pid", base / "refs.pid"]
    for stop in (False, True):
        env = dict(os.environ, TACHYON_GIT=str(guard), TEST_GUARD=os.environ["TACHYON_GIT"],
                   TEST_HELPER=str(CLIENT.with_name("tachyon-io")), TEST_STOP=str(int(stop)))
        proc = subprocess.Popen([client, "clone", "-q", URL, "overlap"], cwd=base, env=env,
                                start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            if stop:
                for _ in range(500):
                    if (markers[1].exists() and markers[1].stat().st_size) or proc.poll() is not None:
                        break
                    time.sleep(0.02)
                assert markers[1].exists(), "ref update never overlapped checkout"
                proc.terminate()
            _, err = proc.communicate(timeout=10)
            assert proc.returncode == (143 if stop else 97), err
            assert not (base / "overlap").exists() and not list(base.glob(".tachyon-*"))
            for marker in markers:
                try:
                    os.kill(int(marker.read_text()), 0)
                except ProcessLookupError:
                    marker.unlink()
                else:
                    raise AssertionError(f"{marker.name} worker survived clone failure")
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    print("Ref failure and cancellation both reaped the parallel checkout and discarded the stage.")


def compatibility(base, source):
    # The replacement binary checks the argument boundaries, exit status, and
    # stdin preservation of Git's remaining command surface.
    fake = base / "argument recorder"
    fake.write_text('#!/bin/sh\nprintf "%s\\000" "$@"\ncat\nexit 37\n')
    fake.chmod(0o755)
    for args in [("rebase", "--onto", "a b", "a^", "x"),
                 ("-C", "a b", "status", "--porcelain=v2", "-z"),
                 ("clone", "--bare", URL, "destination"), ("clone", "--depth=7", URL),
                 ("clone", "https://gitlab.com/example/project.git", "local project"),
                 ("clone", "https://bitbucket.org/example/project.git"),
                 ("clone", "git@github.com:example/project.git"),
                 ("clone", "https://git.example.invalid/group/project.git"),
                 ("cat-file", "--batch-check"), ("commit", "-m", "$(false) ; echo bad", ""),
                 ("push", "--atomic", "origin", "main")]:
        res = subprocess.run([CLIENT, *args], input=b"stdin", capture_output=True, cwd=base,
                             env=dict(os.environ, TACHYON_GIT=str(fake)))
        assert res.returncode == 37 and res.stdout == b"".join(a.encode()+b"\0" for a in args)+b"stdin", res
    result = run(base, CLIENT, "clone", "-q", source, "local")
    assert b"delegating to Git" in result.stderr and not git(base / "local", "status", "--porcelain")
    for args in [("status", "--porcelain=v2", "-z"), ("rev-parse", "HEAD~2"),
                 ("ls-tree", "-z", "HEAD"), ("log", "-1", "--format=%s")]:
        assert run(source, CLIENT, *args).stdout == git(source, *args)
    target = base / "occupied"
    target.mkdir()
    (target / "keep").write_text("original")
    run(base, CLIENT, "clone", "-q", source, target, code=128)
    assert (target / "keep").read_text() == "original"
    helper = CLIENT.with_name("tachyon-io")
    stage = base / "stage"
    stage.mkdir()
    run(base, helper, "publish", stage, target, code=1)
    assert stage.exists() and (target / "keep").read_text() == "original"
    run(base, CLIENT, "clone", "-q", URL, "failed", env={"TEST_BAD_PACKET": "yes"}, code=97)
    for key in ("http.https://GitHub.com/.proxy", "http.https://*.com/.proxy",
                "core.hooksPath", "branch.autoSetupRebase", "index.version"):
        run(base, CLIENT, "clone", "-q", URL, "failed", code=97, env={
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": "always" if key == "branch.autoSetupRebase" else "1",
        })
    run(base, CLIENT, "clone", "-q", URL, "failed", code=97, env={
        "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "hook.test.event",
        "GIT_CONFIG_VALUE_0": "reference-transaction", "GIT_CONFIG_KEY_1": "hook.test.command",
        "GIT_CONFIG_VALUE_1": "true",
    })
    # Git expands includes before the client decides which URL lookups to run.
    included = base / "included"
    config = base / "global"
    config.write_text("[include]\n    path = included\n")
    for prefix, expected in (("https://github.com/", 1), ("https://example.invalid/", 0)):
        included.write_text(f'[url "file:///fixture/"]\n    insteadOf = {prefix}\n')
        run(base, helper, "check", GIT, base, URL, code=expected, env={"GIT_CONFIG_GLOBAL": str(config)})
    assert not (base / "failed").exists() and not list(base.glob(".tachyon-*"))
    ready = base / "ready"
    proc = subprocess.Popen([CLIENT, "clone", "-q", URL, "interrupted"], cwd=base,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, TEST_PAUSE=str(ready)))
    try:
        for _ in range(500):
            if ready.exists() or proc.poll() is not None:
                break
            time.sleep(0.02)
        assert ready.exists()
        proc.terminate()
        proc.communicate(timeout=10)
        assert proc.returncode == 143, proc.returncode
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert not (base / "interrupted").exists() and not list(base.glob(".tachyon-*"))
    print("CLI delegation, stdin, literal arguments, interrupt cleanup and no-replace publication passed.")


def main():
    for key in list(os.environ):
        if key.startswith(("GIT_", "TACHYON_", "TEST_")):
            del os.environ[key]
    with tempfile.TemporaryDirectory(prefix="tachyon-test-") as tmp:
        base = Path(tmp).resolve()
        # Never let an unexpected fallback access a remote during offline tests.
        guard = base / "guard"
        guard.write_text('#!/bin/sh\nif test "$1" = clone; then\n'
                         '  for a in "$@"; do case "$a" in https:*) exit 97;; esac; done\n'
                         'fi\nexec /usr/bin/git "$@"\n')
        guard.chmod(0o755)
        os.environ.update(HOME=str(base), XDG_CONFIG_HOME=str(base), GIT_CONFIG_NOSYSTEM="1",
                          GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                          GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                          LC_ALL="C", GIT_PROTOCOL="version=2", GIT_NO_LAZY_FETCH="1",
                          TACHYON_TRACE="1", TACHYON_GIT=str(guard))
        source = fixture(base)
        os.environ["TEST_ORIGIN"] = str(source)
        check_clones(base, source)
        check_pinned(base, source)
        compatibility(base, source)
        check_parallel_cleanup(base)
        check_history(base, source)


if __name__ == "__main__":
    main()
