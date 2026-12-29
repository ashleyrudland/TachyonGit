#!/usr/bin/env python3
"""Check full-clone connectivity across independently indexed packs, offline."""
from hashlib import sha1
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

from pack import entry, ofs, pack

ROOT = Path(__file__).resolve().parents[1]


def build_driver(tmp):
    build = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else tmp
    if (build / "graph-driver").is_file():
        return build / "graph-driver"
    objects = [build / "sha1.o", build / "ubc_check.o"]
    if not all(obj.is_file() for obj in objects):
        objects = [tmp / obj.name for obj in objects]
        for obj in objects:
            subprocess.run([*shlex.split(os.environ.get("CC", "cc")), "-O2", "-c",
                            f"third_party/sha1dc/{obj.stem}.c", "-o", obj], cwd=ROOT, check=True)
    driver = tmp / "graph-driver"
    subprocess.run([*shlex.split(os.environ.get("CXX", "c++")), "-std=c++23", "-O2",
                    "-Wall", "-Wextra", "-Wpedantic", "-pthread", "-Isrc",
                    "tests/graph_driver.cpp", "src/fast_index.cpp", *objects, "-lz",
                    *([] if sys.platform == "darwin" else ["-lcrypto"]), "-o", driver],
                   cwd=ROOT, check=True)
    return driver


def oid(kind, body):
    return sha1(kind + b" " + str(len(body)).encode() + b"\0" + body).digest()


def commit(tree, parents=(), extra=b""):
    lines = b"".join(b"parent " + parent.hex().encode() + b"\n" for parent in parents)
    identity = b"Test <test@example.invalid> 1234567890 +0000\n"
    return (b"tree " + tree.hex().encode() + b"\n" + lines +
            b"author " + identity + b"committer " + identity + extra + b"\nmessage\n")


def tag(target, kind):
    return b"object " + target.hex().encode() + b"\ntype " + kind + b"\ntag v1\n\nmessage\n"


def cases():
    # Expected driver status: 0 proven, 1 deferred to Git, 2 indexer declined.
    blob = b"hello\n"
    blob_id = oid(b"blob", blob)
    missing = b"\x99" * 20
    tree = b"100644 file\0" + blob_id + b"160000 submodule\0" + missing
    tree_id = oid(b"tree", tree)
    parent = commit(tree_id)
    parent_id = oid(b"commit", parent)
    tip = commit(tree_id, [parent_id], b"gpgsig test\n continuation\n")
    tip_id = oid(b"commit", tip)
    files = pack(entry(3, blob))
    dirs = pack(entry(2, tree))
    commits = pack(entry(1, tip) + entry(1, parent), 2)
    tags = pack(entry(4, tag(tip_id, b"commit")))
    yield "no packs", [], 1
    yield "empty pack", [pack(b"", 0)], 1
    yield "four connected packs and an external gitlink", [tags, commits, dirs, files], 0
    yield "object repeated across packs", [files, files, dirs, commits, tags], 0
    yield "missing blob", [dirs, commits, tags], 1
    yield "missing tree", [files, commits, tags], 1
    yield "missing parent", [pack(entry(1, tip)), files, dirs], 1
    yield "missing second parent", [pack(entry(1, commit(tree_id, [parent_id, missing]))),
                                    commits, files, dirs], 1
    yield "missing tag target", [tags, dirs, files], 1
    yield "mistyped tag", [pack(entry(4, tag(blob_id, b"commit"))), files], 1
    yield "mistyped commit root", [pack(entry(1, commit(blob_id))), files], 1
    yield "mistyped subtree", [pack(entry(2, b"40000 dir\0" + blob_id)), files], 1
    yield "truncated tree", [pack(entry(2, tree[:-1])), files], 1
    yield "invalid mode", [pack(entry(2, b"260000 dir\0" + blob_id)), files], 1
    yield "unknown metadata", [pack(entry(1, commit(tree_id, extra=b"other header\n"))),
                               files, dirs], 1
    yield "corrupt pack alongside a complete one", [files, files[:-1] + bytes([files[-1] ^ 1])], 2
    # A literal delta turns an empty tree into one with a required child.
    base = entry(2, b"")
    delta = ofs(len(base), bytes([0, len(tree), len(tree)]) + tree)
    packed = pack(base + delta, 2)
    yield "OFS tree with missing edge", [packed], 1
    yield "complete OFS tree", [packed, files, commits], 0


def main():
    with TemporaryDirectory(prefix="tachyon-graph-") as scratch:
        tmp = Path(scratch).resolve()
        driver = build_driver(tmp)
        total = 0
        for name, inputs, expected in cases():
            paths = []
            for n, data in enumerate(inputs):
                path = tmp / f"{total}-{n}.pack"
                path.write_bytes(data)
                paths.append(path)
            run = subprocess.run([driver, *paths], timeout=30)
            if run.returncode != expected:
                raise AssertionError((name, run.returncode, expected))
            total += 1
        print(f"{total} multi-pack connectivity tests passed.")


if __name__ == "__main__":
    main()
