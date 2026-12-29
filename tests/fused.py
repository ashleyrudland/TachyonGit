#!/usr/bin/env python3
"""Check the fused depth-one path against a local upload-pack and stock Git."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import shake_256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from integration import CLIENT, URL, git, run


def exercise(base):
    source = base / "source"
    git(base, "init", "-q", "-b", "main", source)
    git(source, "config", "uploadpack.allowFilter", "true")
    git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
    git(source, "commit", "--allow-empty", "-qm", "parent")
    (source / "sub").mkdir()
    # The same object must work at multiple paths, including different modes.
    files = {"regular": b"regular", "executable": b"regular", "sub/copy": b"regular",
             "empty": b"", "sub/data.txt": b"first\nsecond\n", "plain.txt": b"first\nsecond\n"}
    for i in range(32):
        files[f"sub/file {i}"] = b"binary\x00" * 1024 + bytes([i])
    for name, content in files.items():
        (source / name).write_bytes(content)
    (source / "executable").chmod(0o755)
    (source / "link").symlink_to("regular")
    git(source, "add", ".")
    parent = git(source, "rev-parse", "HEAD").decode().strip()
    git(source, "update-index", "--add", "--cacheinfo", f"160000,{parent},module")
    git(source, "commit", "-qm", "snapshot")
    pin = git(source, "rev-parse", "HEAD").decode().strip()
    cmd = (CLIENT, "clone", "-q", "--depth=1", "--no-tags")
    marker = b"fused checkout"

    def check(name, revision=pin, *options, **env):
        dest = base / name
        if revision:
            env.update(TACHYON_ACTION_SHA=revision, TEST_PIN_WANT=revision)
        result = run(base, *cmd, *options, URL, dest, env=env)
        assert b"clone complete" in result.stderr, result.stderr
        assert git(dest, "rev-parse", "HEAD").decode().strip() == (
            revision or git(source, "rev-parse", "HEAD").decode().strip())
        assert git(dest, "rev-list", "--count", "HEAD") == b"1\n"
        git(dest, "fsck", "--full", "--no-dangling")
        if "--no-checkout" in options:
            assert list(dest.iterdir()) == [dest / ".git"] and not (dest / ".git/index").exists()
            return result.stderr
        assert git(dest, "ls-files", "--stage", "-z") == git(source, "ls-files", "--stage", "-z")
        assert not git(dest, "status", "--porcelain", "--untracked-files=all")
        for relative, expected in files.items():
            assert not (dest / relative).is_symlink()
            assert (dest / relative).read_bytes() == expected, relative
        assert os.readlink(dest / "link") == "regular" and (dest / "module").is_dir()
        assert (dest / "executable").stat().st_mode & 0o111
        assert not (dest / "regular").stat().st_mode & 0o111
        assert not os.path.samefile(dest / "regular", dest / "sub/copy")
        return result.stderr

    for log in (check("pinned"), check("ordinary", None)):
        assert marker in log and b"packet index" in log, log
    whole = check("whole pack", TACHYON_PACKETS="0")
    assert marker in whole and b"packet index" not in whole, whole
    separate = check("separate checkout", TACHYON_FUSED="0", TACHYON_PACKETS="1")
    assert marker not in separate and b"packet index" not in separate and b"native checkout" in separate, separate
    assert marker not in check("no worktree", pin, "--no-checkout")
    assert marker not in check("Git indexer", TACHYON_GIT_INDEX="1")
    assert marker not in check("Git checkout", TACHYON_GIT_CHECKOUT="1")
    assert marker in check("retry", TEST_INTERRUPT_PACK="once")
    failed = base / "interrupted"
    run(base, *cmd, URL, failed, env=dict(TACHYON_ACTION_SHA=pin, TEST_INTERRUPT_PACK="always"), code=1)
    assert not failed.exists() and not list(base.glob(".tachyon-*"))
    corrupt = run(base, *cmd, URL, failed, env=dict(TACHYON_ACTION_SHA=pin, TEST_BAD_TRAILER="1"), code=1)
    assert b"replaying pack through Git index-pack" in corrupt.stderr and marker not in corrupt.stderr, corrupt.stderr
    assert not failed.exists() and not list(base.glob(".tachyon-*"))
    # Final verification must still reject a modified, fully written stage.
    late = run(base, *cmd, URL, failed, env=dict(TACHYON_ACTION_SHA=pin, TEST_DIRTY="1"), code=1)
    assert marker in late.stderr and b"pinned checkout did not match its tree" in late.stderr
    assert not failed.exists() and not list(base.glob(".tachyon-*"))

    # The root defines a macro, the nested directory applies it, and a later
    # pattern overrides it. These paths all share the unchanged plain.txt blob.
    extra = {".gitattributes": b"[attr]wintext text eol=crlf\nplain.txt custom-flag\n",
             "sub/.gitattributes": b"*.txt wintext\nkeep.txt eol=lf\n*.id text eol=lf ident\n",
             "sub/keep.txt": files["plain.txt"], "plain.id": b"$Id$\n", "sub/expand.id": b"$Id$\n"}
    # Force more than one conversion batch and exercise argument boundaries.
    batch = [f"sub/file {n:03} " + "a" * 210 + ".txt" for n in range(300)]
    extra.update({name: files["plain.txt"] for name in batch})
    files.update(extra)
    for name, data in extra.items():
        (source / name).write_bytes(data)
    git(source, "add", *extra)
    git(source, "commit", "-qm", "nested conversion")
    files["sub/data.txt"] = b"first\r\nsecond\r\n"
    for name in batch:
        files[name] = files["sub/data.txt"]
    oid = git(source, "rev-parse", "HEAD:sub/expand.id").strip()
    files["sub/expand.id"] = b"$Id: " + oid + b" $\n"
    for name, revision in [("pinned attributes", git(source, "rev-parse", "HEAD").decode().strip()),
                           ("ordinary attributes", None)]:
        log = check(name, revision)
        assert marker in log and b"applying Git worktree conversions" in log, log

    # Eight incompressible files per lane leave multiple whole objects on
    # either side of the gate, independent of packet and object ordering.
    (source / "bulk").mkdir()
    for i in range(32):
        name = f"bulk/{i:02}"
        files[name] = shake_256(name.encode()).digest(64 * 1024)
        (source / name).write_bytes(files[name])
    git(source, "add", "bulk")
    git(source, "commit", "-qm", "packet fixture")
    revision = git(source, "rev-parse", "HEAD").decode().strip()
    for name, faults in [("packets", {}), ("packet retry", {"TEST_INTERRUPT_PACK": "once"}),
                         ("packet corruption", {"TEST_BAD_TRAILER": "1"})]:
        dest, release = base / name, base / (name + ".release")
        env = dict(TEST_PACKET_RELEASE=str(release), **faults)
        corrupt = "TEST_BAD_TRAILER" in faults
        with ThreadPoolExecutor(max_workers=1) as pool:
            if corrupt:
                env.update(TACHYON_ACTION_SHA=revision, TEST_PIN_WANT=revision)
                future = pool.submit(run, base, *cmd, URL, dest, env=env, code=1)
            else:
                future = pool.submit(check, name, revision, **env)
            try:
                deadline = time.monotonic() + 8
                while not any(p.read_bytes() == files["bulk/" + p.name]
                              for p in base.glob(".tachyon-*/bulk/*")):
                    if future.done() or time.monotonic() >= deadline:
                        raise AssertionError("no complete file before the packet gate")
                    time.sleep(0.01)
                assert not os.path.lexists(dest) and not list(base.glob(".tachyon-*/.git/index"))
            finally:
                release.touch()
            result = future.result()
        log = result.stderr if corrupt else result
        assert b"fixture: holding packet response" in log, log
        assert not list(base.glob(".tachyon-*"))
        if corrupt:
            assert b"replaying pack through Git index-pack" in log, log
            assert marker not in log and not os.path.lexists(dest), log
        else:
            assert b"packet index" in log and marker in log, log
            if faults:
                assert b"retrying interrupted pack" in log, log
    print("Fused checkout passed repeated objects, modes, conversion, packet overlap, rollback and fsck.")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        guard = root / "local-git"
        guard.write_text('#!/bin/sh\nif test "$1" = clone; then exit 97; fi\n'
                         'if test "$TEST_DIRTY" = 1 && test "$1" = -C && test "$3" = status; then\n'
                         '    echo modified > "$2/regular"\nfi\nexec /usr/bin/git "$@"\n')
        guard.chmod(0o755)
        os.environ.clear()
        os.environ.update(PATH="/usr/bin:/bin", HOME=str(root), GIT_CONFIG_NOSYSTEM="1",
                          GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                          GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                          GIT_PROTOCOL="version=2", GIT_NO_LAZY_FETCH="1", TACHYON_GIT=str(guard),
                          TEST_ORIGIN=str(root / "source"), TACHYON_TRACE="1")
        exercise(root)
