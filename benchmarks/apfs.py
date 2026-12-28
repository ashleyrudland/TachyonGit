#!/usr/bin/env python3
"""Isolate repeated-blob checkout on macOS. No network or clone time included.

Build the production helper, then run on an APFS volume with other jobs idle:
    python3 benchmarks/apfs.py --helper build/tachyon-io --output benchmarks/apfs-results.json
"""
import argparse
import os
from pathlib import Path
import random
from statistics import median
import subprocess
import sys
import tempfile
import time

from bench import digest, machine, utc, write_results

GIT = "/usr/bin/git"
MIB = 1024 * 1024
NAMES = ("stock", "apfs", "ordinary")


def benchmark(args, base):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
    env.update(HOME=str(base), XDG_CONFIG_HOME=str(base), GIT_CONFIG_NOSYSTEM="1",
               GIT_ALLOW_PROTOCOL="file", GIT_NO_LAZY_FETCH="1", LC_ALL="C",
               GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
               GIT_AUTHOR_DATE="1700000000 +0000", GIT_COMMITTER_DATE="1700000000 +0000")

    def git(cwd, *cmd, data=None):
        return subprocess.check_output([GIT, *cmd], cwd=cwd, env=env, input=data)

    # Create just the Git objects and index. No pre-existing checkout is a
    # source for any of the timed writes or filesystem clones.
    repo = base / "source"
    git(base, "init", "-q", "--object-format=sha1", "-b", "main", repo)
    seed = 44
    payload = random.Random(seed).randbytes(args.mib * MIB)
    oid = git(repo, "hash-object", "-w", "--stdin", data=payload).decode().strip()
    paths = [f"assets/{i:04d}.dat" for i in range(args.copies)]
    records = "".join(f"100644 {oid}\t{path}\n" for path in paths)
    git(repo, "update-index", "--index-info", data=records.encode())
    git(repo, "commit", "-qm", "repeated assets")
    git(repo, "repack", "-adq")
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    index = git(repo, "ls-files", "--stage", "-z")
    result = {
        "scope": "Synthetic local checkout only. Shared packed Git objects, fresh empty worktrees, no network.",
        "method": ("Sequential trials in rotating order. No warmup or filesystem cache flush. "
                   "Wall time includes process startup, worktree materialization and writing the index. "
                   "Setup, verification and teardown are excluded. All first samples count in the medians."),
        "commands": {
            "stock": "git read-tree --reset -u HEAD",
            "apfs": "TACHYON_TRACE=1 tachyon-io checkout $WORKTREE $HEAD",
            "ordinary": "TACHYON_NO_APFS=1 TACHYON_TRACE=1 tachyon-io checkout $WORKTREE $HEAD",
        },
        "host": machine(GIT), "helper_sha256": digest(args.helper.read_bytes()),
        "fixture": {"seed": seed, "files": len(paths), "blob_bytes": len(payload),
                    "unique_blobs": 1, "logical_bytes": len(payload) * len(paths),
                    "head": head, "oid": oid, "mode": "100644"},
        "checks": "All bytes, mode, distinct inodes, link count, Git stage entries and clean status.",
        "runs": [],
    }
    for iteration in range(args.runs):
        order = NAMES if (iteration // 3) % 2 == 0 else NAMES[::-1]
        offset = iteration % 3
        for label in order[offset:] + order[:offset]:
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                dest = Path(tmp) / "work"
                git(base, "clone", "--quiet", "--local", "--no-checkout", repo, dest)
                if (dest / ".git/index").exists() or list(dest.iterdir()) != [dest / ".git"]:
                    raise RuntimeError("checkout fixture is not empty")
                cmd = [GIT, "read-tree", "--reset", "-u", "HEAD"]
                settings = env.copy()
                if label != "stock":
                    cmd = [args.helper, "checkout", dest, head]
                    settings["TACHYON_TRACE"] = "1"
                    if label == "ordinary":
                        settings["TACHYON_NO_APFS"] = "1"
                started = utc()
                start = time.perf_counter_ns()
                proc = subprocess.run(cmd, cwd=dest, env=settings, capture_output=True, check=True)
                elapsed = (time.perf_counter_ns() - start) / 1e9
                if label != "stock" and (proc.stdout != b"ok\n" or b"native checkout" not in proc.stderr):
                    raise RuntimeError(f"{label} failed to use native checkout: {proc.stderr!r}")
                marker = f"APFS cloned {len(paths)-1} repeated files".encode()
                if (label == "apfs" and marker not in proc.stderr) or (
                        label != "apfs" and b"APFS cloned" in proc.stderr):
                    raise RuntimeError(f"unexpected clonefile count for {label}: {proc.stderr!r}")
                if git(dest, "ls-files", "--stage", "-z") != index or git(dest, "status", "--porcelain"):
                    raise RuntimeError(f"index or status mismatch in {label}")
                inodes = set()
                for path in paths:
                    file = dest / path
                    info = file.lstat()
                    if (info.st_ino in inodes or info.st_nlink != 1 or info.st_mode & 0o100 or
                            not file.is_file() or file.is_symlink() or file.read_bytes() != payload):
                        raise RuntimeError(f"invalid worktree file in {label}: {path}")
                    inodes.add(info.st_ino)
                row = {"label": label, "trial": iteration + 1, "started": started,
                       "seconds": elapsed, "verified": True,
                       "apfs_copies": len(paths) - 1 if label == "apfs" else 0}
                result["runs"].append(row)
                print(f"{iteration + 1} {label:8s} {elapsed:.6f}s", flush=True)
    samples = {name: [r["seconds"] for r in result["runs"] if r["label"] == name] for name in NAMES}
    medians = {name: median(values) for name, values in samples.items()}
    result["first_seconds"] = {name: values[0] for name, values in samples.items()}
    result["median_seconds"] = medians
    result["median_speedup_vs_stock"] = medians["stock"] / medians["apfs"]
    result["median_speedup_vs_ordinary"] = medians["ordinary"] / medians["apfs"]
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--helper", type=Path, default=Path("build/tachyon-io"))
    p.add_argument("--output", type=Path, default=Path("benchmarks/apfs-results.json"))
    p.add_argument("--copies", type=int, default=192)
    p.add_argument("--mib", type=int, default=2)
    p.add_argument("--runs", type=int, default=5)
    args = p.parse_args()
    if sys.platform != "darwin" or not args.helper.is_file():
        p.error("requires macOS and a built tachyon-io helper")
    if args.runs < 1 or args.copies < 2 or not 1 <= args.mib <= 2 or args.mib * args.copies > 8192:
        p.error("use positive runs, at least 2 copies, 1 or 2 MiB per blob and at most 8 GiB total")
    args.helper = args.helper.resolve()
    with tempfile.TemporaryDirectory(prefix="tachyon-apfs-") as tmp:
        result = benchmark(args, Path(tmp).resolve())
    write_results(args.output, result)
    print(f"Median checkout speedup vs stock Git: {result['median_speedup_vs_stock']:.2f}x")


if __name__ == "__main__":
    main()
