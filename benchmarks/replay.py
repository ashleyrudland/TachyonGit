#!/usr/bin/env python3
"""Measure two pinned clone builds linked to replay_http.cpp, with no network or server."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import stat
from statistics import median
import subprocess
import tempfile
import time

from actions_report import public_repo
from actions_trial import check, inspect

URL = "https://github.com/fixture/sample.git"


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def worktree(root):
    # Git status may trust the newly written index's stat records. Check every
    # byte independently, including ignored files, symlink targets and modes.
    digest = hashlib.sha256()

    def visit(folder, prefix=b""):
        for item in sorted(os.scandir(folder), key=lambda e: e.name):
            if folder == root and item.name == ".git":
                continue
            mode = item.stat(follow_symlinks=False).st_mode
            name = prefix + os.fsencode(item.name)
            digest.update(name + b"\0" + mode.to_bytes(4, "big"))
            if stat.S_ISDIR(mode):
                visit(item.path, name + b"/")
            elif stat.S_ISLNK(mode):
                digest.update(os.fsencode(os.readlink(item.path)) + b"\0")
            else:
                check(stat.S_ISREG(mode), "unexpected filesystem entry")
                digest.update(file_digest(item.path))

    visit(root)
    return digest.hexdigest()


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def trial(binary, folder, sha, candidate):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        env = dict(HOME=str(root), PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1",
                   TG_REPLAY=str(folder), TACHYON_ACTION_SHA=sha, TACHYON_LANES="8",
                   TACHYON_ACTION_TUNE="1", TACHYON_TRACE="1", TACHYON_FUSED="0", TACHYON_PACKETS="0")
        if candidate:
            env["TACHYON_FUSED"] = "1"
        command = [binary, "clone", "-q", "--depth=1", "--no-tags", URL, "trial"]
        before = cpu()
        start = time.monotonic()
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=600)
        wall = time.monotonic() - start
        used = cpu() - before
        log = result.stderr
        check(result.returncode == 0 and b"tachyon: clone complete" in log, "native replay failed")
        marks = re.findall(rb"^tachyon: phase ([a-z-]+) ([0-9.]+)s elapsed ([0-9.]+)s", log, re.M)
        phases = {key.decode(): float(value) for key, value, _ in marks}
        elapsed = {key.decode(): float(value) for key, _, value in marks}
        check({"fetch-and-index", "checkout", "publish"} <= phases.keys(), "missing phase timings")
        mode = "fused" if b"fused checkout" in log else "native" if b"native checkout" in log else "git"
        state = inspect(root / "trial", "fixture/sample", sha)
        state["worktree"] = worktree(root / "trial")
        return dict(seconds=wall, cpu_seconds=used, phases=phases, elapsed=elapsed, checkout=mode,
                    index_replays=log.count(b"replaying pack")), state


def summary(pairs):
    runs = {}
    for key in ("base", "candidate"):
        values = [p[key] for p in pairs]
        runs[key] = dict(seconds=math.fsum(v["seconds"] for v in values),
                         median_seconds=median(v["seconds"] for v in values),
                         cpu_seconds=math.fsum(v["cpu_seconds"] for v in values),
                         median_cpu_seconds=median(v["cpu_seconds"] for v in values),
                         median_phases={k: median(v["phases"][k] for v in values)
                                        for k in values[0]["phases"]},
                         checkouts=Counter(v["checkout"] for v in values),
                         index_replays=sum(v["index_replays"] for v in values))
    return dict(pairs=len(pairs), **runs, wins=sum(p["speedup"] > 1 for p in pairs),
                median_speedup=median(p["speedup"] for p in pairs),
                aggregate_speedup=runs["base"]["seconds"] / runs["candidate"]["seconds"])


def benchmark(args, name):
    check(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", name), "invalid fixture name")
    folder = args.inputs.resolve() / name
    manifest = json.loads((folder / "manifest.json").read_bytes())
    sha = (folder / "pin").read_text().strip()
    check(public_repo(manifest["repo"]) and re.fullmatch("[0-9a-f]{40}", sha)
          and sha == manifest["sha"], "invalid replay identity")
    packs = [manifest["meta"], *manifest["shards"]]
    for pack in packs:
        check(re.fullmatch(r"(meta|[0-9]+)\.pack", pack["file"])
              and (folder / pack["file"]).stat().st_size == pack["bytes"]
              and file_digest(folder / pack["file"]).hex() == pack["sha256"], "pack checksum mismatch")
    pairs, reference = [], None
    for i in range(args.rounds + 1):
        # One verified warmup pair, then AB, BA, AB, BA on fresh directories.
        order = ["candidate", "base"] if i and i % 2 == 0 else ["base", "candidate"]
        pair = dict(order=order)
        for key in order:
            pair[key], state = trial(getattr(args, key).resolve(), folder, sha, key == "candidate")
            if reference is None:
                reference = state
                check(state["files"] == manifest["files"], "wrong fixture file count")
            check(state == reference, "worktree, index, refs or HEAD differ from initial baseline")
        if i:
            pair["speedup"] = pair["base"]["seconds"] / pair["candidate"]["seconds"]
            pairs.append(pair)
    result = summary(pairs)
    print(manifest["repo"], json.dumps(result), flush=True)
    return dict(repo=manifest["repo"], sha=sha, files=reference["files"], worktree=reference["worktree"],
                index=reference["index"], pack_bytes=sum(p["bytes"] for p in packs),
                summary=result, measurements=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "candidate", "inputs", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--repo", action="append", required=True)
    parser.add_argument("--rounds", type=int, default=4)
    args = parser.parse_args()
    check(args.rounds > 0 and len(set(args.repo)) == len(args.repo), "invalid rounds or duplicate fixture")
    projects = [benchmark(args, name) for name in args.repo]
    totals = summary([pair for project in projects for pair in project["measurements"]])
    report = dict(os=platform.system(), arch=platform.machine(), rounds=args.rounds,
                  warmup_pairs_per_repo=1, projects=projects, summary=totals)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print("Overall", json.dumps(totals))
