#!/usr/bin/env python3
"""Regenerate the checked-in results page directly from verified observations."""
import json
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
CASES = {
    "git": "Git · full history",
    "vscode": "VS Code · depth one",
    "rust": "Rust · depth one",
    "linux-no-checkout": "Linux · depth one, no checkout",
    "git-tree": "Git · sparse",
    "vscode-tree": "VS Code · sparse",
    "linux-tree": "Linux · sparse",
}


def load(name):
    return json.loads((HERE / name).read_text())


def timings(rows):
    return ", ".join(f"{r['seconds']:.2f}" for r in rows)


def render(data):
    def samples(case, label):
        rows = [r for r in data["runs"] if r["repo"] == case and r["label"] == label
                and "error" not in r and not r.get("delegated_clone")]
        for r in rows:
            if r["connectivity"] != "ok" or r["returncode"] or r["clean"] is False:
                raise ValueError("invalid observation")
            if label != "stock" and "tachyon: clone complete" not in r["stderr"]:
                raise ValueError("missing native completion trace")
        return rows

    def seconds(rows):
        return median(r["seconds"] for r in rows)

    comparing, trial, files = [], [], []
    for case, name in CASES.items():
        stock = samples(case, "stock")
        original = samples(case, "four-lanes")
        final = samples(case, "release")
        if len(stock) != 3 or len(original) != 3 or len(final) != 3:
            raise ValueError(f"incomplete measurement for {case}")
        state = stock[0]["state"]
        for r in stock + original + final:
            if state != r["state"] or stock[0]["command"][1:] != r["command"][1:]:
                raise ValueError(f"command or state mismatch for {case}")
        before, after = seconds(stock), seconds(final)
        paths = state.get("head_paths", state["tracked"])
        materialized = state.get("materialized", "—" if case == "linux-no-checkout" else paths)
        count = f"{paths:,}" if materialized == paths else f"{paths:,} / {materialized:,}" if isinstance(materialized, int) else f"{paths:,} / 0"
        comparing.append(f"| {name} | {count} | {before:.2f} s | {after:.2f} s | {before/after:.2f}× | {(1-after/before)*100:.1f}% |")
        trial.append(f"| {name} | {timings(stock)} | {timings(final)} | {timings(original)} |")
        pack = lambda rows: median(r["pack_bytes"] for r in rows) / (1024 ** 2)
        files.append(f"| {name} | `{state['head'][:12]}` | {pack(stock):.2f} | {pack(final):.2f} |")

    pack = load("pack-results.json")
    local = []
    for row in pack["results"]:
        if not row["byte_identical"]:
            raise ValueError("pack index mismatch")
        m = row["median_seconds"]
        local.append(f"| {row['repo']} | {row['objects']:,} | {m['git']:.3f} s | {m['native']:.3f} s | {m['git']/m['native']:.2f}× |")
    projection = load("on-demand-results.json")
    hinted = load("path-results.json")
    p, q = [projection["medians"][k] for k in ("stock", "tachyon")]
    baseline = seconds(samples("linux-no-checkout", "stock"))
    full_budget = seconds(samples("git", "stock")) / 100
    full_mib = median(r["pack_bytes"] for r in samples("git", "release")) / 1024**2
    if len({(r["binary_sha256"], r["helper_sha256"]) for case in CASES
            for r in samples(case, "release")}) != 1:
        raise ValueError("mixed release binaries")
    for experiment in (projection, hinted):
        if len(experiment["runs"]) != 6 or any(
            r.get("error") or r["connectivity"] != "ok"
            or r["state"] != experiment["runs"][0]["state"]
            for r in experiment["runs"]
        ):
            raise ValueError("inconsistent first-file experiment")
    join = "\n".join
    return f"""# Cold GitHub clones on Apple M2 Pro

This earlier benchmark series used the four-connection client. See the [new full-clone and background results](FULL.md) for the updated implementation.

**28 December 2026** · macOS 27.0.1 · Apple M2 Pro, 8 performance and 4 efficiency cores · 32 GiB · case-insensitive APFS · Apple Git 2.54.0 · FTLC 0.5.2 and Apple Clang 21

**No like-for-like clone reached 100×.** The biggest reduction in data came from asking for individual Git objects when a task needed one path. The full Git clone used independent history ranges and returned a complete offline repository.

## Before and after

![Cold GitHub clone time comparisons](clone-times.png)

Both columns show the median of three fresh GitHub clones using identical arguments. These timings include command startup, transfer, indexing, ref setup and the requested checkout through process exit. Speedup is stock time divided by final time. A negative saving means the final build took longer.

| Repository and mode | Paths at HEAD / checked out | Stock Git | Final build | Speedup | Time saved |
| --- | ---: | ---: | ---: | ---: | ---: |
{join(comparing)}

A single path count means the entire worktree was requested. Ordinary depth-one runs include all files at the tip. Linux with no checkout still receives the entire tip's objects. The sparse rows use exactly `--sparse --depth=1 --filter=tree:0` on both sides. Sparse results describe a root-only worktree.

Linux had 13 case-colliding path pairs on this volume. Stock Git finished a depth-one worktree in 119.49 seconds with a collision warning and a dirty checkout. The harness excluded that result. No complete Linux worktree speedup is claimed.

## Repeatability

All times below are in seconds. The earlier four-connection build used platform SHA-1 for object hashes. The final build adds SHA1DC, stricter config handling, extra clone flags, interrupt cleanup and on-demand path support. Only the final build is included in the speedup column above. No attempt was made to control the remote server, CDN, Wi-Fi or other activity on the Mac.

| Repository and mode | Stock samples | Final samples | Earlier build samples |
| --- | ---: | ---: | ---: |
{join(trial)}

The Linux sparse stock times ranged from 2.65 to 25.42 seconds. Two slow stock runs drive that median. The first final-build Linux run without a checkout took 179 seconds, including 70.43 seconds waiting for the first refs. All these observations are retained. Trials were grouped by executable for the repeat runs. The first-file experiment below alternated clients. Treat the ratios as observations on one machine and connection.

## How much data changed?

Stored Git pack sizes in MiB exclude indexes, worktree files, TLS and HTTP overhead. History partitioning can change GitHub's delta choices. Independent blob batches can also use more bytes than one pack.

| Repository and mode | HEAD | Stock MiB | Final MiB |
| --- | --- | ---: | ---: |
{join(files)}

**What 100× would require for Git's full history.** The target is {full_budget:.2f} seconds from launch to a usable checkout. At the observed {full_mib:.2f} MiB of final pack data, even spending the entire budget on transfer requires {full_mib/full_budget:.0f} MiB/s of payload. That leaves no extra time for startup, server work, verification or checkout. This estimate applies to the measured pack representation. It explains why optimizing the local indexer alone cannot close the gap on this connection.

## Reading one file without a checkout

Three alternating pairs each ran the same two commands with an empty destination. This experiment used a separate build with on-demand lookup enabled. Neither client knew the path at clone time. Both returned the same 6,034-byte README. A separate offline read with stock Git verified the file after timing.

```sh
git clone --quiet --depth=1 --no-checkout --filter=tree:0 https://github.com/torvalds/linux.git linux
git -C linux show HEAD:README
```

| Median measurement | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Clone alone | {p['clone_seconds']:.3f} s | {q['clone_seconds']:.3f} s |
| Clone through final README byte | {p['first_file_seconds']:.3f} s | {q['first_file_seconds']:.3f} s |
| Stored pack bytes after reading | {p['pack_bytes']:,} | {q['pack_bytes']:,} |

On-demand projection delivered the file **{projection['first_file_speedup']:.2f}× faster** and used **{p['pack_bytes']/q['pack_bytes']:.0f}× fewer pack bytes**. With the optional `TACHYON_PREFETCH=README` hint in a separate earlier experiment, the median through the first file was {hinted['medians']['tachyon']['first_file_seconds']:.2f} s versus {hinted['medians']['stock']['first_file_seconds']:.2f} s for stock. That experiment supplied the candidate with the path in advance.

**Where the 100× threshold changes.** The stock depth-one Linux clone without a checkout took {baseline:.2f} s to get all tip objects. Adding `--filter=tree:0` gave a {q['clone_seconds']:.2f} s TachyonGit startup, a {baseline/q['clone_seconds']:.0f}× change in time to a commit-only repository. Stock Git also reached {p['clone_seconds']:.2f} s with that filter. This changes the data available locally and shifts work to subsequent reads. It does not demonstrate a 100× implementation speedup.

## Pack indexing in isolation

Three paired process runs per downloaded pack, alternating execution order. Each wrote a fresh index. All 12 candidate indexes matched stock Git byte for byte. The native indexer used SHA1DC for object IDs. OS page caching was allowed, and concurrent clone runs could affect timing. These measurements exclude downloads and worktree creation.

| Input | Objects | Git index-pack | Native indexer | Speedup |
| --- | ---: | ---: | ---: | ---: |
{join(local)}

Four checkout workers gave the lowest median in a separate local Git read-tree test. On VS Code, 1 / 4 / 8 workers took 2.76 / 1.54 / 1.68 seconds. On Rust they took 6.44 / 3.36 / 3.65 seconds. These measurements informed the Git checkout fallback.

## How to audit the numbers

Each network trial started without a previous repository, alternates, or a local object cache. Git independently compared HEAD, branch, upstream, origin, refspec, refs and symbolic targets, shallow boundaries and a digest of all staged modes, paths and object IDs. Sparse trials also checked skip-worktree bits, tracked paths, patterns and promisor configuration. No-checkout trials required an empty worktree and absent index. Validation ran outside the timer with lazy fetching disabled. A connectivity check is lighter than a full byte-by-byte fsck. All final rows required a native completion trace. Some Git plumbing, including checkout for complex attributes, still runs on this path.

The workloads adapt ideas from Git's [p0006 checkout](https://github.com/git/git/blob/b8df996a24bc06948c56486b388fbc1434fcb18b/t/perf/p0006-read-tree-checkout.sh), [p5302 index-pack](https://github.com/git/git/blob/b8df996a24bc06948c56486b388fbc1434fcb18b/t/perf/p5302-pack-index.sh) and [p5600 partial clone](https://github.com/git/git/blob/b8df996a24bc06948c56486b388fbc1434fcb18b/t/perf/p5600-partial-clone.sh) tests. Those upstream tests run locally. This project's GitHub network harness uses its own commands and validation.

[Run instructions](../README.md#verify-and-benchmark) · [Clone samples](clone-results.json) · [On-demand reads](on-demand-results.json) · [Prefetch trials](path-results.json) · [Indexing trials](pack-results.json) · [Checkout diagnostics](checkout-results.json)
"""


if __name__ == "__main__":
    (HERE / "RESULTS.md").write_text(render(load("clone-results.json")))
