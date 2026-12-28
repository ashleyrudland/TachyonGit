#!/usr/bin/env python3
"""Offline checkout cross-checks. Pass --large for the 301,000-path stress test."""
import argparse
import os
from pathlib import Path
import resource
import shlex
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FALLBACK = 42


def build_driver(tmp, build):
    if build:
        existing = build.resolve() / "checkout-driver"
        if existing.is_file():
            return existing
    driver = tmp / "checkout-driver"
    subprocess.run([
        *shlex.split(os.environ.get("CXX", "c++")), "-std=c++23", "-O2",
        "-Wall", "-Wextra", "-Wpedantic", "-pthread", "-Isrc",
        "tests/checkout_driver.cpp", "src/checkout.cpp", "src/objects.cpp",
        "-lz", *([] if sys.platform == "darwin" else ["-lcrypto"]), "-o", driver,
    ], cwd=ROOT, check=True)
    return driver


def run(cwd, *argv, data=None, expect=0):
    result = subprocess.run(argv, cwd=cwd, input=data, capture_output=True)
    if result.returncode != expect:
        raise AssertionError((argv, result.returncode, result.stderr.decode(errors="replace")))
    if expect == FALLBACK:
        assert not result.stdout, "partial stdout would corrupt Git fallback"
    return result.stdout


def git(cwd, *args, data=None):
    return run(cwd, "git", *args, data=data)


def fixture(tmp):
    repo = tmp / "source"
    git(tmp, "init", "--object-format=sha1", "-q", "-b", "main", repo)
    (repo / "binary").write_bytes(b"\x00\xff\r\n\x01")
    (repo / "empty").touch()
    (repo / ".gitattributes").write_text("*.cpp diff=cpp\n")
    (repo / "link").symlink_to("binary")
    for i in range(540):
        path = repo / f"dir{i % 17}" / "nested" / f"file {i}.cpp"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((f"line {i}\n" * (i % 29)).encode())
        if i % 11 == 0:
            path.chmod(0o755)
    (repo / "dir0/link").symlink_to("../binary")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "initial")
    parent = git(repo, "rev-parse", "HEAD").decode().strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{parent},dependency")
    # Highly similar revisions reliably produce binary pack deltas.
    for i in range(12):
        (repo / "large").write_bytes(b"many unchanged lines\n" * 200 + f"edit {i}\n".encode())
        git(repo, "add", "large")
        git(repo, "commit", "-qm", f"revision {i}")
    return repo


def reads(repo, driver):
    blob = git(repo, "rev-parse", "HEAD:binary").decode().strip()
    for args in [
        ("rev-parse", "HEAD"), ("cat-file", "-t", "HEAD"), ("cat-file", "-s", blob),
        ("cat-file", "-p", blob), ("cat-file", "-p", "HEAD"),
        ("cat-file", "-p", "HEAD^{tree}"), ("ls-tree", "HEAD"),
        ("ls-tree", "-r", "HEAD"), ("ls-tree", "-r", "--name-only", "HEAD"),
    ]:
        assert run(repo, driver, "read", *args) == git(repo, *args), args
    for args in [("rev-parse", "HEAD~2"), ("cat-file", "-p", "HEAD:binary"),
                 ("cat-file", "-s", "1" * 40), ("ls-tree", "-z", "HEAD")]:
        run(repo, driver, "read", *args, expect=FALLBACK)


def packs(tmp, repo, driver):
    ids = b"".join(line.split()[0] + b"\n"
                   for line in git(repo, "rev-list", "--objects", "HEAD").splitlines())
    expected = git(repo, "cat-file", "--batch", data=ids)
    assert run(repo, driver, "batch", ".git", data=ids) == expected
    for kind, flag in [(6, "--delta-base-offset"), (7, "--no-delta-base-offset")]:
        store = tmp / f"pack-{kind}"
        folder = store / "objects/pack"
        folder.mkdir(parents=True)
        git(repo, "pack-objects", "--all", flag, folder / "pack", data=b"")
        idx = next(folder.glob("*.idx"))
        pack = idx.with_suffix(".pack").read_bytes()
        entries = git(repo, "verify-pack", "-v", idx).splitlines()
        delta_types = {(pack[int(parts[4])] >> 4) & 7 for parts in map(bytes.split, entries)
                       if len(parts) == 7 and len(parts[0]) == 40}
        assert delta_types == {kind}, delta_types
        assert run(repo, driver, "batch", store, data=ids) == expected
        idx.chmod(0o600)  # Git creates these isolated fixture indexes read-only.
        idx.write_bytes(idx.read_bytes()[:128])
        run(repo, driver, "batch", store, data=ids, expect=FALLBACK)
    print("Loose objects, OFS_DELTA, REF_DELTA and truncated indexes passed.")


def compare_checkout(tmp, repo, driver):
    stock, native = tmp / "stock", tmp / "native"
    for stage in (stock, native):
        git(tmp, "clone", "-q", "--no-checkout", repo, stage)
    git(stock, "read-tree", "--reset", "-u", "HEAD")
    head = git(repo, "rev-parse", "HEAD").strip()
    run(tmp, driver, "checkout", native, head)
    assert git(stock, "ls-files", "--stage", "-z") == git(native, "ls-files", "--stage", "-z")
    assert git(native, "status", "--porcelain", "-z") == b""
    assert git(native, "write-tree") == git(repo, "rev-parse", "HEAD^{tree}")
    git(native, "fsck", "--strict", "--no-dangling")
    for path in stock.rglob("*"):
        relative = path.relative_to(stock)
        if relative.parts[0] == ".git":
            continue
        other = native / relative
        assert path.lstat().st_mode == other.lstat().st_mode, relative
        if path.is_symlink():
            assert os.readlink(path) == os.readlink(other), relative
        elif path.is_file():
            assert path.read_bytes() == other.read_bytes(), relative
    (native / "binary").write_bytes(b"keep this edit")
    run(tmp, driver, "checkout", native, head, expect=FALLBACK)
    assert (native / "binary").read_bytes() == b"keep this edit"
    print("Parallel checkout, links, gitlinks, file modes, index and working tree passed.")


def repeated_checkout(tmp, driver):
    repo = tmp / "repeated-source"
    git(tmp, "init", "--object-format=sha1", "-q", "-b", "main", repo)
    payload = bytes(range(256)) * 16
    oid = git(repo, "hash-object", "-w", "--stdin", data=payload).decode().strip()
    paths = [f"d{i % 11}/copy-{i:03}" for i in range(220)]
    records = "".join(f"{'100755' if i % 3 == 0 else '100644'} {oid}\t{path}\n"
                      for i, path in enumerate(paths))
    git(repo, "update-index", "--index-info", data=records.encode())
    git(repo, "commit", "-qm", "one blob, many names and two modes")
    git(repo, "repack", "-adq")
    head = git(repo, "rev-parse", "HEAD").strip()
    trace = dict(os.environ, TACHYON_TRACE="1")
    trace.pop("TACHYON_NO_APFS", None)
    clones_supported = False
    if sys.platform == "darwin":
        import ctypes
        # Probe the volume actually hosting the temporary checkout. External
        # drives and network mounts can legitimately lack clonefile support.
        (tmp / "probe").write_bytes(payload)
        clones_supported = ctypes.CDLL(None).clonefile(
            os.fsencode(tmp / "probe"), os.fsencode(tmp / "probe-copy"), 0) == 0

    for name in ("auto", "ordinary", "rollback"):
        stage = tmp / name
        git(tmp, "clone", "-q", "--no-checkout", repo, stage)
        env = dict(trace, TACHYON_NO_APFS="1") if name == "ordinary" else trace

        def limit_index():
            # Allow each file, then fail the larger index write after all
            # duplicate names exist. No race or fault injection in the client.
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))

        result = subprocess.run([driver, "checkout", stage, head], capture_output=True,
                                env=env, preexec_fn=limit_index if name == "rollback" else None)
        if clones_supported and name != "ordinary":
            assert b"APFS cloned 218 repeated files" in result.stderr, result.stderr
        else:
            assert b"APFS cloned" not in result.stderr, result.stderr
        if name == "rollback":
            assert result.returncode == FALLBACK
            assert list(stage.iterdir()) == [stage / ".git"]
            assert not list((stage / ".git").glob("index*"))
            continue
        assert result.returncode == 0, result.stderr
        assert git(stage, "ls-files", "--stage") == git(repo, "ls-files", "--stage")
        assert not git(stage, "status", "--porcelain")
        inodes = set()
        for i, path in enumerate(paths):
            file = stage / path
            info = file.stat()
            assert info.st_nlink == 1 and info.st_ino not in inodes
            inodes.add(info.st_ino)
            assert bool(info.st_mode & 0o100) == (i % 3 == 0)
            assert file.read_bytes() == payload
        (stage / paths[3]).write_bytes(b"private change")
        assert (stage / paths[0]).read_bytes() == payload
        assert git(stage, "diff", "--name-only").splitlines() == [paths[3].encode()]
    mode = "APFS copy-on-write" if clones_supported else "ordinary filesystem"
    print(f"Repeated blobs on {mode}, independent edits, fallback and rollback passed.")


def large_checkout(tmp, driver):
    # Use Git's tree plumbing to avoid creating a second large worktree just
    # for the fixture. Each directory has 1,000 indexed paths and two modes.
    repo = tmp / "large"
    git(tmp, "init", "--object-format=sha1", "-q", "-b", "main", repo)

    def make_tree(records):
        return git(repo, "mktree", data="".join(records).encode()).decode().strip()

    def checkout_tree(tree, ordinary=False):
        head = git(repo, "commit-tree", tree, "-m", "large checkout").strip()
        git(repo, "update-ref", "HEAD", head)
        git(repo, "repack", "-adq")
        env = dict(os.environ, TACHYON_NO_APFS="1") if ordinary else os.environ
        subprocess.run([driver, "checkout", repo, head], env=env, check=True)
        assert git(repo, "write-tree").strip().decode() == tree
        assert not git(repo, "status", "--porcelain")

    # Force a single 96-object batch past the reader's 256 MiB expansion
    # limit. The worktree itself must be reconstructed without Git fallback.
    blob = git(repo, "hash-object", "-w", "--stdin", data=b"x" * (3 * 1024 * 1024)).decode().strip()
    tree = make_tree(f"100644 blob {blob}\tpart-{i:02}\n" for i in range(96))
    checkout_tree(tree, ordinary=True)
    assert (repo / "part-95").stat().st_size == 3 * 1024 * 1024
    print("Large-blob batch splitting passed.", flush=True)

    repo = tmp / "wide"
    git(tmp, "init", "--object-format=sha1", "-q", "-b", "main", repo)
    empty = git(repo, "hash-object", "-w", "--stdin", data=b"").decode().strip()
    child = make_tree(f"{'100755' if i % 2 else '100644'} blob {empty}\tfile-{i:03}\n"
                      for i in range(1000))
    tree = make_tree(f"040000 tree {child}\tdir-{i:03}\n" for i in range(301))
    checkout_tree(tree)
    assert git(repo, "ls-files", "-z").count(b"\0") == 301000
    assert (repo / "dir-300/file-999").stat().st_mode & 0o100
    assert not (repo / "dir-000/file-000").stat().st_mode & 0o100
    print("301,000-path checkout, index tree, file modes and clean status passed.", flush=True)


def rejected_trees(tmp, repo, driver):
    stage = tmp / "reject"
    git(tmp, "clone", "-q", "--no-checkout", repo, stage)
    original = (stage / ".git/HEAD").read_bytes()

    def object_id(kind, content):
        return git(stage, "hash-object", "--literally", "-w", "-t", kind,
                   "--stdin", data=content).strip()

    blob = bytes.fromhex(object_id("blob", b"ordinary text").decode())

    def entry(name, raw=blob, mode=b"100644"):
        return mode + b" " + name + b"\0" + raw

    def reject(payload):
        tree = object_id("tree", payload)
        commit = object_id("commit", b"tree " + tree + b"\n\nfixture\n")
        run(tmp, driver, "checkout", stage, commit, expect=FALLBACK)
        assert list(stage.iterdir()) == [stage / ".git"]
        assert (stage / ".git/HEAD").read_bytes() == original
        assert not (stage / ".git/index").exists()
        assert not (stage / ".git/index.lock").exists()

    for name in (b".git", b".GiT", b".", b"..", b".git.", b".git ", b"git~1",
                 b"a/../../outside", b"bad\\path", b"control\x01", b".\xe2\x80\x8bgit"):
        reject(entry(name))
    if (stage / ".GiT").exists():
        reject(entry(b"NAME") + entry(b"name"))
    reject(entry(b".gitmodules", mode=b"120000"))
    reject(entry(b"same") + entry(b"same"))
    reject(entry(b"truncated")[:-2])
    # A bad symlink encountered *after* a regular file exercises rollback.
    bad = bytes.fromhex(object_id("blob", b"bad\0link").decode())
    reject(entry(b"first") + entry(b"last", bad, b"120000"))
    for rule in (b"* text eol=crlf", b"* filter=custom", b"* working-tree-encoding=UTF-16"):
        reject(entry(b".gitattributes", bytes.fromhex(object_id("blob", rule).decode())))
    assert not (tmp / "outside").exists()
    print("Unsafe paths, no-clobber, rollback and attribute fallback passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, nargs="?")
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="tachyon-objects-") as scratch:
        tmp = Path(scratch).resolve()
        driver = build_driver(tmp, args.build)
        for key in list(os.environ):
            if key.startswith("GIT_"):
                del os.environ[key]
        os.environ.update(HOME=str(tmp), XDG_CONFIG_HOME=str(tmp), GIT_CONFIG_NOSYSTEM="1",
                          GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                          GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                          LC_ALL="C")
        repo = fixture(tmp)
        reads(repo, driver)
        packs(tmp, repo, driver)
        git(repo, "repack", "-adq")
        git(repo, "pack-refs", "--all")
        reads(repo, driver)
        compare_checkout(tmp, repo, driver)
        repeated_checkout(tmp, driver)
        rejected_trees(tmp, repo, driver)
        if args.large:
            large_checkout(tmp, driver)


if __name__ == "__main__":
    main()
