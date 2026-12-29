#!/usr/bin/env python3
"""Offline worktree-first transactions. Run against the local upload-pack fixture build."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import time

from integration import CLIENT, URL, fixture, git, run


def setup(base):
    for key in list(os.environ):
        if key.startswith(("GIT_", "TACHYON_", "TEST_")):
            del os.environ[key]
    guard = base / "guard"
    guard.write_text("""#!/bin/sh
set -eu
export GIT_ALLOW_PROTOCOL=file
root=${0%/*}
if test "$1" = -C; then cd "$2"; shift 2; fi
case "$1" in
  clone) exit 97 ;;
  fetch)
    printf '%s\\n' "$PWD" >> "$root/fetches"
    case " $* " in *" .git/tachyon-import-"*)
      while test -f "$root/hold"; do sleep 0.02; done
      exec /usr/bin/git "$@" ;;
    esac
    case " $* " in
      *" --unshallow "*) test -f .git/shallow || exit 95 ;;
      *" --no-update-shallow "*) test "${TEST_REFS_ONLY:-}" = 1 && test ! -e .git/shallow || exit 95 ;;
      *) exit 95 ;;
    esac
    case " $* " in *" origin "*) ;; *) exit 94 ;; esac
    while test -f "$root/hold"; do sleep 0.02; done
    if test -f "$root/fail"; then exit 93; fi
    exec /usr/bin/git -c "url.$TEST_URI.insteadOf=$TEST_URL" "$@" ;;
  *) exec /usr/bin/git "$@" ;;
esac
""")
    guard.chmod(0o755)
    (base / "fetches").touch()
    os.environ.update(HOME=str(base), XDG_CONFIG_HOME=str(base), GIT_CONFIG_NOSYSTEM="1",
                      GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                      GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                      LC_ALL="C", GIT_PROTOCOL="version=2", GIT_TERMINAL_PROMPT="0",
                      TACHYON_TRACE="1", TACHYON_GIT=str(guard))
    source = fixture(base)
    # A branch and annotated tag unreachable from default HEAD must both arrive.
    git(source, "checkout", "-q", "other")
    (source / "only-on-other").write_text("separate history\n")
    git(source, "add", "only-on-other")
    git(source, "commit", "-qm", "other tip")
    git(source, "tag", "-a", "side-release", "-m", "side")
    git(source, "checkout", "-q", "feature/default")
    os.environ.update(TEST_ORIGIN=str(source), TEST_URI=source.as_uri(), TEST_URL=URL)
    stock = base / "stock"
    git(base, "clone", "-q", source.as_uri(), stock)
    return stock


def calls(repo):
    return (repo.parent / "fetches").read_text().splitlines().count(str(repo))


def pending(repo, stock):
    assert (repo / ".git/tachyon-history").is_file()
    assert git(repo, "rev-list", "--count", "HEAD") == b"1\n"
    assert git(repo, "rev-parse", "--is-shallow-repository") == b"true\n"
    assert not git(repo, "tag", "--list")
    assert b"tagopt" not in git(repo, "config", "--get-regexp", r"^remote\.origin\.")
    assert git(repo, "rev-parse", "HEAD") == git(stock, "rev-parse", "HEAD")
    assert git(repo, "ls-files", "-s", "-z") == git(stock, "ls-files", "-s", "-z")
    assert not git(repo, "status", "--porcelain")
    assert (repo / "sub/nested/data.txt").read_bytes() == b"data\x00"
    assert (repo / "sub/link").is_symlink() and os.access(repo / "tool", os.X_OK)
    git(repo, "fsck", "--full")


def completed(repo, stock, local_changes=False):
    assert not (repo / ".git/tachyon-history").exists()
    assert git(repo, "rev-parse", "--is-shallow-repository") == b"false\n"
    assert git(repo, "config", "remote.origin.url").strip() == URL.encode()
    refs = ("for-each-ref", "--format=%(refname) %(objectname) %(symref)")
    checks = [("config", "--get-all", "remote.origin.fetch"), ("symbolic-ref", "HEAD"),
              ("rev-parse", "--symbolic-full-name", "@{upstream}"),
              (*refs, "refs/remotes", "refs/tags")]
    if not local_changes:
        checks.extend([refs, ("ls-files", "-s", "-z"), ("status", "--porcelain"),
                       ("rev-list", "--count", "--all")])
    for args in checks:
        assert git(repo, *args) == git(stock, *args), (repo, args)
    git(repo, "fsck", "--full")


def start(base, name, mode="1", *options):
    repo = base / name
    # Scope opt-in to the initial clone. Later wrapper invocations only have
    # the repository marker to tell them whether they should fetch history.
    result = run(base, CLIENT, "clone", *options, URL, repo, env={"TACHYON_WORKTREE_FIRST": mode})
    expected = (b"clone complete" if options else b"worktree ready, background download started"
                if mode in ("background", "parallel") else b"worktree ready, history deferred")
    assert expected in result.stderr, result.stderr
    if not options:
        assert b"packet index" in result.stderr and b"fused checkout" in result.stderr, result.stderr
    return repo


def edits(base, stock):
    repo = start(base, "working copy")
    pending(repo, stock)
    assert not run(base, CLIENT, "-C", repo, "status", "--porcelain").stdout
    assert run(repo, CLIENT, "branch", "--show-current").stdout == b"feature/default\n"
    run(repo, CLIENT, "log", "-1", env={"GIT_NO_LAZY_FETCH": "1"})
    (repo / "README").write_text("local commit\n")
    run(repo, CLIENT, "add", "README")
    run(repo, CLIENT, "commit", "-qm", "local work")
    tip = git(repo, "rev-parse", "HEAD")
    (repo / "README").write_text("still editing\n")
    (repo / "new file").write_text("untracked\n")
    before = run(repo, CLIENT, "status", "--porcelain").stdout
    assert before and calls(repo) == 0 and (repo / ".git/tachyon-history").is_file()
    assert run(base, CLIENT, "-C", repo, "log", "-1", "--format=%H").stdout == tip
    completed(repo, stock, local_changes=True)
    assert git(repo, "rev-parse", "HEAD^") == git(stock, "rev-parse", "HEAD")
    assert git(repo, "show", "HEAD:README") == b"local commit\n"
    assert git(repo, "status", "--porcelain") == before
    assert (repo / "README").read_text() == "still editing\n"
    assert (repo / "new file").read_text() == "untracked\n"
    run(repo, CLIENT, "log", "-1")
    assert calls(repo) == 1


@contextmanager
def blocked(base):
    gate = base / "hold"
    gate.touch()
    try:
        yield
    finally:
        gate.unlink(missing_ok=True)


def wait_for_fetch(repo):
    deadline = time.monotonic() + 10
    while not calls(repo) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls(repo) == 1, (repo, calls(repo))


def maintenance(base, stock):
    # Git can detach a repack after a local commit. Its final shallow-file
    # rewrite replaces the inode even when no boundary changed. Hold the
    # same maintenance lock and make that race deterministic.
    repo = start(base, "maintenance")
    db = repo / ".git"
    lock = db / "objects/maintenance.lock"
    lock.touch(exist_ok=False)
    reader = subprocess.Popen([CLIENT, "log", "-1", "--format=%H"], cwd=repo,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        try:
            with (db / "tachyon-history").open() as marker:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and reader.poll() is None:
                    try:
                        fcntl.flock(marker, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        break
                    fcntl.flock(marker, fcntl.LOCK_UN)
                    time.sleep(0.01)
                else:
                    raise AssertionError("hydration worker did not acquire its marker")
            time.sleep(0.15)
            assert reader.poll() is None and calls(repo) == 0
            shallow = db / "shallow"
            replacement = db / "shallow.lock"
            replacement.write_bytes(shallow.read_bytes())
            replacement.replace(shallow)
        finally:
            lock.unlink()
        out, err = reader.communicate(timeout=15)
        assert reader.returncode == 0 and out == git(stock, "rev-parse", "HEAD"), err
        assert calls(repo) == 1
        completed(repo, stock)
    finally:
        if reader.poll() is None:
            reader.kill()
            reader.wait()


def concurrent(base, stock, background):
    readers = []
    try:
        with blocked(base):
            if background:
                # Capturing both pipes must return before the detached fetch can exit.
                repo = start(base, "detached worker", "background")
                wait_for_fetch(repo)
                assert not run(base, CLIENT, "-C", repo, "status", "--porcelain").stdout
            else:
                repo = start(base, "concurrent readers")
                assert calls(repo) == 0
            pending(repo, stock)
            for i in range(2):
                command = [CLIENT, "-C", repo] if i == 0 else [CLIENT]
                readers.append(subprocess.Popen([*command, "log", "-1", "--format=%H"],
                                                cwd=base if i == 0 else repo, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE))
                wait_for_fetch(repo)
            time.sleep(0.25)
            assert all(p.poll() is None for p in readers), "a reader returned before history was available"
            assert calls(repo) == 1
        for reader in readers:
            out, err = reader.communicate(timeout=15)
            assert reader.returncode == 0 and out == git(stock, "rev-parse", "HEAD"), err
        completed(repo, stock)
        assert calls(repo) == 1
    finally:
        for reader in readers:
            if reader.poll() is None:
                reader.kill()
                reader.wait()


def retry(base, stock, background=False):
    failure = base / "fail"
    failure.touch()
    try:
        if background:
            repo = start(base, "failed background", "background")
            wait_for_fetch(repo)
        else:
            repo = start(base, "retry")
        result = run(repo, CLIENT, "log", "-1", code=128)
        assert not result.stdout and calls(repo) == (2 if background else 1)
        pending(repo, stock)
        assert (repo / ".git/tachyon-history").read_text() == URL + "\n"
    finally:
        failure.unlink(missing_ok=True)
    if background:
        run(repo / "sub", CLIENT, "merge", "--ff-only", "origin/feature/default")
    else:
        run(base, CLIENT, "-C", repo, "checkout", "-q", "feature/default")
    completed(repo, stock)
    assert calls(repo) == (3 if background else 2)


def ref_transaction_retry(base, stock):
    # A tag created locally can reject the atomic ref update *after* Git
    # has removed .git/shallow. A retry must neither clobber it nor claim
    # success until the missing branch and tags have been imported.
    repo = start(base, "ref conflict")
    git(repo, "tag", "side-release", "HEAD")
    run(repo, CLIENT, "log", "-1", code=128)
    assert not (repo / ".git/shallow").exists()
    assert (repo / ".git/tachyon-history").exists() and calls(repo) == 1
    retry_env = {"TEST_REFS_ONLY": "1"}
    git(repo, "remote", "set-url", "origin", "https://github.com/fixture/changed.git")
    run(repo, CLIENT, "log", "-1", env=retry_env, code=128)
    assert calls(repo) == 1
    git(repo, "remote", "set-url", "origin", URL)
    run(repo, CLIENT, "log", "-1", env=retry_env, code=128)
    assert calls(repo) == 2 and (repo / ".git/tachyon-history").exists()
    assert git(repo, "rev-parse", "side-release") == git(repo, "rev-parse", "HEAD")
    assert not git(repo, "for-each-ref", "refs/remotes/origin/other")
    git(repo, "tag", "-d", "side-release")
    run(base, CLIENT, "-C", repo, "log", "-1", env=retry_env)
    assert calls(repo) == 3
    completed(repo, stock)


def manual_unshallow(base, stock):
    repo = start(base, "manual unshallow")
    git(repo, "-c", "protocol.allow=never", "-c", "protocol.file.allow=always",
        "-c", f"url.{os.environ['TEST_URI']}.insteadOf={URL}", "fetch", "--unshallow", "--tags", "origin")
    assert (repo / ".git/tachyon-history").exists() and not (repo / ".git/shallow").exists()
    run(repo, CLIENT, "log", "-1")
    assert calls(repo) == 0
    completed(repo, stock)


def parallel(base, stock):
    with blocked(base):
        repo = start(base, "parallel transfer", "parallel")
        wait_for_fetch(repo)
        pending(repo, stock)
        (repo / "README").write_text("edited during import\n")
        run(repo, CLIENT, "add", "README")
        run(repo, CLIENT, "commit", "-qm", "local change")
        tip = git(repo, "rev-parse", "HEAD")
        (repo / "README").write_text("second local edit\n")
    run(repo, CLIENT, "log", "-1")
    output = (repo / ".git/tachyon-history.log").read_text()
    assert "Parallel history imported" in output, output
    assert not list((repo / ".git").glob("tachyon-import-*"))
    assert git(repo, "rev-parse", "HEAD") == tip
    assert git(repo, "rev-parse", "HEAD^") == git(stock, "rev-parse", "HEAD")
    assert (repo / "README").read_text() == "second local edit\n"
    completed(repo, stock, local_changes=True)
    assert calls(repo) == 1


def changed_config(base, stock):
    repo = start(base, "changed config", "lazy")
    git(repo, "branch", "keep-local")
    saved = git(repo, "rev-parse", "keep-local")
    git(repo, "update-ref", "refs/remotes/origin/keep-local", "HEAD")
    git(repo, "config", "fetch.prune", "true")
    git(repo, "config", "remote.origin.fetch", "+refs/heads/other:refs/heads/keep-local")
    git(repo, "remote", "set-url", "origin", "https://github.com/fixture/changed.git")
    run(repo, CLIENT, "log", "-1", code=128)
    assert calls(repo) == 0
    pending(repo, stock)
    git(repo, "remote", "set-url", "origin", URL)
    run(repo, CLIENT, "log", "-1")
    assert git(repo, "rev-parse", "keep-local") == saved
    assert git(repo, "rev-parse", "origin/keep-local") == saved
    assert git(repo, "rev-parse", "origin/other") == git(stock, "rev-parse", "origin/other")
    assert not (repo / ".git/tachyon-history").exists()
    assert git(repo, "rev-parse", "--is-shallow-repository") == b"false\n"
    git(repo, "fsck", "--full")


def local_checkout(base, stock):
    repo = start(base, "local checkout", "lazy")
    (repo / "README").write_text("temporary edit\n")
    run(repo, CLIENT, "checkout", "--", "README")
    assert (repo / "README").read_bytes() == (stock / "README").read_bytes()
    assert run(repo, CLIENT, "show", "HEAD:README").stdout == (stock / "README").read_bytes()
    assert calls(repo) == 0
    pending(repo, stock)
    assert run(repo, CLIENT, "show", "--stat").stdout == git(stock, "show", "--stat")
    assert calls(repo) == 1
    completed(repo, stock)


def controls(base):
    manual = base / "unmarked"
    git(base, "clone", "-q", "--depth=1", Path(os.environ["TEST_ORIGIN"]).as_uri(), manual)
    for repo in (manual, start(base, "explicit", "1", "--depth=1"),
                 start(base, "explicit background", "background", "--depth", "1")):
        assert not (repo / ".git/tachyon-history").exists()
        run(base, CLIENT, "-C", repo, "log", "-1")
        run(repo, CLIENT, "log", "-1", env={"TACHYON_WORKTREE_FIRST": "1"})
        assert git(repo, "rev-list", "--count", "HEAD") == b"1\n"
        assert calls(repo) == 0


def main():
    with tempfile.TemporaryDirectory(prefix="tachyon-history-") as tmp:
        base = Path(tmp).resolve()
        stock = setup(base)
        controls(base)
        local_checkout(base, stock)
        changed_config(base, stock)
        edits(base, stock)
        maintenance(base, stock)
        concurrent(base, stock, background=False)
        concurrent(base, stock, background=True)
        parallel(base, stock)
        retry(base, stock)
        retry(base, stock, background=True)
        ref_transaction_retry(base, stock)
        manual_unshallow(base, stock)
    print("Offline history, local edits, shared fetch, manual unshallow and atomic ref retries passed.")


if __name__ == "__main__":
    main()
