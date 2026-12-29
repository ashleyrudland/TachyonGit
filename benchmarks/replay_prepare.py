#!/usr/bin/env python3
"""Prepare pinned public Git source snapshots for deterministic local replay."""
import argparse
from collections import defaultdict, deque
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

# Same public revisions as the hosted 20-project streaming comparison.
PINS = {
    "nginx/nginx": "a6e4d98bcac55fce38eafd4d1541dd56be755a42",
    "Homebrew/brew": "cb03e5f217eecdd1bb94594660269c23a8795633",
    "git/git": "b8df996a24bc06948c56486b388fbc1434fcb18b",
    "golang/go": "d8a24c1c9c551029d7e96bede05c9824b3d5a9aa",
    "torvalds/linux": "ec4bfec84a86f7dc056c3d44d7bf27e394e2c2d7",
}


def git(directory, *args, data=b"", output=None):
    env = dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https", GIT_NO_LAZY_FETCH="1",
               GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
    return subprocess.run(["/usr/bin/git", *args], cwd=directory, env=env, check=True,
                          input=data, stdout=output or subprocess.PIPE).stdout


def layout(source, pin):
    # Traverse directories breadth first. Shared subtrees and repeated files
    # contribute a single want, even when a blob also supplies attributes.
    children = defaultdict(list)
    attrs = set()
    files = 0
    for entry in git(source, "ls-tree", "-zrt", pin).split(b"\0"):
        if not entry:
            continue
        desc, path = entry.split(b"\t", 1)
        _, kind, oid = desc.split()
        parent, _, name = path.rpartition(b"/")
        files += kind != b"tree"
        if kind == b"commit":
            continue
        children[parent].append((kind, path, oid))
        if name == b".gitattributes" and kind == b"blob":
            attrs.add(oid)
    seen, pending, blobs = set(), deque([b""]), []
    while pending:
        for kind, path, oid in children[pending.popleft()]:
            if oid in seen:
                continue
            seen.add(oid)
            if kind == b"tree":
                pending.append(path)
            else:
                blobs.append(oid)
    return files, blobs, attrs


def groups(blobs):
    # Match TACHYON_ACTION_TUNE=1, TACHYON_LANES=8. The wire writer
    # orders each group's wants using std::set after assigning stripes.
    lanes = min(8, (len(blobs) + 511) // 512)
    count = (len(blobs) + 7999) // 8000
    stripe = 1
    if len(blobs) >= 4096:
        stripe = 32
        count = (count + lanes - 1) // lanes * lanes
    shards = [[] for _ in range(max(count, lanes))]
    for i, oid in enumerate(blobs):
        shards[(i // stripe) % len(shards)].append(oid)
    return [sorted(shard) for shard in shards]


def pack(source, target, stem, wants, metadata=False):
    ids = b"".join(oid + b"\n" for oid in wants)
    (target / (stem + ".wants")).write_bytes(ids)
    path = target / (stem + ".pack")
    extra = ["--filter=blob:none", "--revs"] if metadata else []
    with path.open("xb") as out:
        git(source, "pack-objects", "--stdout", "--threads=1", "--delta-base-offset",
            "--quiet", *extra, data=ids, output=out)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return dict(file=path.name, bytes=path.stat().st_size, sha256=digest.hexdigest(),
                first=wants[0].decode(), count=len(wants))


def record(root, repo, source, pin):
    dest = root / repo.split("/")[-1]
    if dest.exists():
        raise FileExistsError(f"Choose a fresh output directory or inspect {dest} first")
    files, blobs, attrs = layout(source, pin)
    with tempfile.TemporaryDirectory(dir=root) as stage:
        target = Path(stage) / dest.name
        target.mkdir()
        (target / "pin").write_text(pin + "\n")
        meta = pack(source, target, "meta", [pin.encode()], True)
        shards = [pack(source, target, f"{i:02}", wants) for i, wants in enumerate(groups(blobs))]
        manifest = dict(repo=repo, sha=pin, files=files, blobs=len(blobs),
                        attributes=sorted(oid.decode() for oid in attrs), meta=meta, shards=shards)
        (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        target.rename(dest)
    print(f"{repo} {pin} {files} files, {len(blobs)} unique blobs, {len(shards)} shards", flush=True)


def prepare(root, repo):
    pin = PINS[repo]
    source = root / "sources" / repo.split("/")[-1]
    head = source / "FETCH_HEAD"
    if not head.is_file() or not head.stat().st_size:
        source.mkdir(parents=True, exist_ok=True)
        git(source, "init", "--bare", "-q")
        git(source, "fetch", "-q", "--no-tags", "--depth=1", f"https://github.com/{repo}.git", pin)
    if git(source, "rev-parse", "FETCH_HEAD^{commit}").decode().strip() != pin:
        raise ValueError(f"Wrong source revision for {repo}")
    record(root, repo, source, pin)


def stress(root):
    # Same paths and sizes. Vary only whether each file reuses one blob or
    # represents a related revision. Let ordinary git pack-objects pick deltas.
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as source:
        git(source, "init", "-q", "--bare")
        content = b"".join(f"{i:06}  sample record\n".encode() for i in range(100000))
        for case in ("repeated", "versions"):
            names = []
            for i in range(128):
                if case == "versions":
                    offset = i * 16384
                    content = content[:offset] + b"#" + content[offset+1:]
                if case == "versions" or not i:
                    oid = git(source, "hash-object", "-w", "--stdin", data=content).strip()
                names.append(b"100644 blob " + oid + f"\tdata-{i:03}.txt\n".encode())
            tree = git(source, "mktree", data=b"".join(names)).strip().decode()
            pin = git(source, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                      "commit-tree", tree, "-m", case).strip().decode()
            record(root, "synthetic/" + case, source, pin)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/fuse/inputs"))
    parser.add_argument("--repo", choices=PINS, action="append")
    parser.add_argument("--stress", action="store_true", help="generate only the two offline stress cases")
    args = parser.parse_args()
    if args.stress:
        if args.repo:
            parser.error("use --stress separately from public projects")
        stress(args.output.resolve())
    else:
        for repo in args.repo or PINS:
            prepare(args.output.resolve(), repo)
