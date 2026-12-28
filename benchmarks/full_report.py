#!/usr/bin/env python3
"""Check the published clone trials and generate FULL.md. Needs Pillow for the chart modules."""
import json
from pathlib import Path
from statistics import median

import full_chart
import ready_chart

HERE = Path(__file__).resolve().parent
MIB = 2 ** 20


def read(name):
    return json.loads((HERE / (name + "-results.json")).read_text())


def depth_table(repos, full):
    data = read("snapshot")
    if data["suite"] != "depth-one-v1" or len(data["runs"]) != len(repos) * 9:
        raise ValueError("incomplete depth-one experiment")
    table = []
    for repo in repos:
        expected = full[repo, "stock"]["state"]
        seconds = []
        for mode in ["stock", "single", "parallel"]:
            runs = [r for r in data["runs"] if r["repo"] == repo and r["mode"] == mode]
            if sorted(r["sample"] for r in runs) != [1, 2, 3]:
                raise ValueError(f"missing depth-one repeats for {repo} {mode}")
            for r in runs:
                state = r["state"]
                if (r.get("error") or r["returncode"] or not state["shallow"] or not state["clean"]
                        or state["fsck_full"] != "ok" or state["alternates"] or state["promisor"]
                        or r["command"][1:] != ["clone", "--depth=1", expected["origin"], "$DEST"]
                        or any(state[k] != expected[k] for k in ("head", "tree", "index_sha256", "tracked"))
                        or (mode != "stock" and "tachyon: clone complete" not in r["stderr"])):
                    raise ValueError(f"unverified snapshot for {repo} {mode}")
            seconds.append(median(r["seconds"] for r in runs))
        stock, single, parallel = seconds
        table.append(f"| {repo} | {stock:.2f} s | {single:.2f} s | {parallel:.2f} s | "
                     f"{single / parallel:.2f}× | {stock / parallel:.2f}× |")
    return "\n".join(table)


def render():
    full, parallel, background, apfs = map(read, ["full", "parallel", "background", "apfs"])
    repos = ("git/git", "curl/curl", "golang/go")
    rows = ready_chart.select(full, parallel)
    controls = ready_chart.select(full, background)
    if (set(rows) != set(repos) or set(controls) != set(repos)
            or parallel["mode"] != "parallel" or background["mode"] != "background"):
        raise ValueError("missing repository or incorrect background mode")
    for suite in [parallel, background]:
        if len(suite["runs"]) != len(rows) or any(not r["verified"] for r in suite["runs"]):
            raise ValueError("expected one successful run per method and repository")
    if any("Parallel history imported" not in r["background_trace"] for r in parallel["runs"]):
        raise ValueError("a parallel import fell back to a different transport")
    if len(apfs["runs"]) != 15 or not all(r["verified"] for r in apfs["runs"]):
        raise ValueError("expected 15 verified local checkouts")
    by_mode = {(r["repo"], r["label"]): r for r in full["runs"]}
    if len(by_mode) != 8 or len(full["runs"]) != len(by_mode):
        raise ValueError("unexpected full-clone run count")
    for (repo, label), r in by_mode.items():
        stock = by_mode[repo, "stock"]
        if ("error" in r or r["returncode"] or r["state"] != stock["state"]
                or r["command"] != stock["command"] or (label != "stock" and not r["native_complete"])):
            raise ValueError(f"unverified result for {repo} {label}")

    timing, control, sizes = [], [], []
    for repo in repos:
        count, baseline, native, ready, total = rows[repo]
        slow_ready, slow_total = controls[repo][-2:]
        timing.append(f"| {repo} | {baseline:.2f} s | {native:.2f} s ({baseline/native:.2f}×) | "
                      f"{ready:.2f} s ({baseline/ready:.2f}×) | {total:.2f} s ({baseline/total:.2f}×) |")
        control.append(f"| {repo} | {slow_ready:.2f} s | {slow_total:.2f} s | {total:.2f} s |")
        original = by_mode[repo, "stock"]
        checkout = next(t["t_rel"] for t in original["trace2"]
                        if t.get("label") == "unpack_trees" and t["event"] == "region_leave")
        trial = next(r for r in parallel["runs"] if r["repo"] == repo)
        sizes.append(f"| {repo} | {count:,} | {original['state']['reachable_objects']:,} | "
                     f"{checkout:.2f} s | {original['pack_bytes']/MIB:.1f} | "
                     f"{by_mode[repo,'ranges']['pack_bytes']/MIB:.1f} | "
                     f"{trial['ready_pack_bytes']/MIB:.1f} | {trial['final_pack_bytes']/MIB:.1f} |")
    git = {label: by_mode["git/git", label] for label in full_chart.SERIES}
    target = git["stock"]["seconds"] / 100
    rate = git["ranges"]["pack_bytes"] / MIB / target
    thin_http = sum(json.loads(line)["response_bytes"] for line in git["thin"]["stderr"].splitlines()
                    if line.startswith('{"event":"tachyon_http"')) / MIB
    ms = {k: t * 1000 for k, t in apfs["median_seconds"].items()}
    join = "\n".join
    return f"""# Time to working files and complete Git history

28 December 2026 · Apple M2 Pro · 32 GiB · macOS 27.0.1 · Apple Git 2.54.0 · FTLC 0.5.2 and Apple Clang 21

**The fastest way to start editing was to fetch the current snapshot first.** On Git’s repository this returned the prompt in {rows['git/git'][3]:.2f} seconds. The fastest complete clone used the synchronous client, which downloaded history immediately and checked out the files once. No trial reached 100×.

## How long did the user wait?

Each row compares the same public GitHub URL and plain `git clone URL repo` arguments. Ratios divide stock Git’s wall time by the indicated time. The last two columns are two milestones in **one** run. The rightmost time includes the initial checkout.

| Repository | Stock Git, complete | TachyonGit, synchronous | Background, files ready | Background, complete |
| --- | ---: | ---: | ---: | ---: |
{join(timing)}

![Elapsed seconds until files and history are available](ready-times.png)

The optional [fast launcher](../GUIDE.md#start-working-before-history-finishes) fetches the tip commit and trees, then requests batches of unique file objects in parallel. The verified checkout has a real index and can accept a commit immediately. The worker downloads independent history ranges into temporary storage and imports remote branches and tags while leaving HEAD, the index and local edits alone. Until then, other Git clients see a shallow repository. A history command such as `git log` through TachyonGit waits for the worker.

## What took the time?

Git’s Trace2 events put the stock checkout region at **0.44 seconds out of 85.79** on git/git. The first pack bytes were visible at {git['stock']['first_pack_seconds']:.2f} seconds and the pack first reached its final size at {git['stock']['final_size_seen_seconds']:.2f} seconds. Receiving, inflating and indexing overlap. The evidence points to the pack pipeline as the main opportunity. Eliminating all checkout time would save only about half a percent here.

| Repository | Files | Reachable objects | Stock checkout | Stock MiB | Synchronous MiB | Ready MiB | Background final MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{join(sizes)}

MiB values measure pack files on disk. Samples can include temporary data, buffering, replay and a background download already in progress. They do not measure exact network traffic. Checkout is Git’s `unpack_trees` region. The stock and synchronous clones included all branches and tags at exit without a prior repository, shared object store or postponed fetch.

![On-disk pack growth during four complete git/git clones](full-progress.png)

For **100×** on git/git, the full command would have to finish in {target:.3f} seconds. Sending just the synchronous run’s {git['ranges']['pack_bytes']/MIB:.1f} MiB of pack data that quickly would require about {rate:.0f} MiB/s, even with zero setup and validation costs. The first nonempty pack sample in that run was at {git['ranges']['first_pack_seconds']:.2f} seconds. A different transfer format or server-side work could change that budget.

## Which experiments helped?

- **Split history at release boundaries.** An earlier eight-connection build took {git['eight']['seconds']:.2f} seconds on git/git. A queue of 16 independent ranges across up to eight connections plus connectivity checks during indexing took {git['ranges']['seconds']:.2f} seconds. These changes were tested together. Go still needed a separate connectivity walk. Repositories without useful release boundaries may use one pack.
- **Allow thin packs across ranges.** This git/git trial took {git['thin']['seconds']:.2f} seconds, with {thin_http:.1f} MiB of HTTP response data and {git['thin']['pack_bytes']/MIB:.1f} MiB of final packs after repairing external delta bases. Independent packs performed better here.
- **Reuse identical files within a new checkout on APFS.** For 192 copies of one 2 MiB blob, median checkout time over five rotated trials was {ms['stock']:.1f} ms for Git, {ms['ordinary']:.1f} ms for native writes and {ms['apfs']:.1f} ms for APFS copies ({apfs['median_speedup_vs_stock']:.2f}× versus Git). The first APFS trial took {apfs['first_seconds']['apfs']*1000:.1f} ms versus {apfs['first_seconds']['stock']*1000:.1f} ms for Git. This synthetic local test reused packed input, with no disk cache flush. It measures checkout alone.

### Why use a parallel history worker?

The first implementation ran a single `git fetch --unshallow --atomic --tags` in the background. It gave a quick prompt but took longer than a stock full clone on every repository. The parallel worker improved total time on all three at the cost of transferring some tip data twice and requiring temporary disk space. For the fastest complete history, use the synchronous client.

| Repository | Single fetch, files ready | Single fetch, complete | Parallel worker, complete |
| --- | ---: | ---: | ---: |
{join(control)}

## How much did parallel file downloads help?

These additional runs use the same `git clone --depth=1 URL repo` arguments in all three columns. They isolate the snapshot phase. No background job runs here. The one-connection client requests a single pack. The parallel client first requests the commit and trees, then distributes the file objects across four connections. This comparison measures the whole change in request strategy, including the extra round trip.

| Repository | Stock Git | One connection | Four connections | One / four | Stock / four |
| --- | ---: | ---: | ---: | ---: | ---: |
{depth_table(repos, by_mode)}

These are medians of three trials per cell with rotating order. Each of the [27 fresh snapshots](snapshot-results.json) passed offline checks for a depth-one boundary, clean files, matching index and tree, and a full object check. During the second round the helper was rebuilt with a change confined to deferred history fetches. That code path was disabled throughout this experiment. The raw data records both builds.

## Checks and limits

The full-clone and background comparisons are **single trials** of each method on fresh directories, grouped by development build. GitHub load, network conditions and concurrent local work varied. The JSON includes timestamps, build hashes for TachyonGit and the exact commands. Results describe these runs, with no estimate of variance for full clones. The [earlier benchmark series](RESULTS.md) has repeated trials for other builds and workloads, including large shallow and sparse trees.

Stock and synchronous times end at process exit. Background totals run from clone launch through a clean `status` and a `log -1` that waits for completion if necessary. Independent validation ran outside those timers. With protocols and lazy fetching disabled, Apple Git ran `fsck --full`, checked clean status, and matched the SHA-256 digests of sorted reachable object IDs, refs and index entries. HEAD, tree, branch, upstream, origin and refspec also matched. All completed full-history trials were free of shallow boundaries, promisor packs and alternates.

The [offline worker tests](../tests/history.py) also exercise edits, commits while the worker is running, concurrent waiters, changed fetch settings and retries. Unsupported Git operations still use installed Git. These custom network trials complement Git’s [performance suite](https://github.com/git/git/tree/master/t/perf). See [protocol v2](https://git-scm.com/docs/gitprotocol-v2) for fetch negotiation and [Git’s fetch documentation](https://git-scm.com/docs/git-fetch) for shallow history.

[Full trials](full-results.json) · [Parallel worker](parallel-results.json) · [Single fetch](background-results.json) · [APFS trials](apfs-results.json) · [Run new measurements](../README.md#live-github-trials)

To verify these datasets and regenerate the report and charts, install Pillow and run the following commands from the project root.

```sh
python3 benchmarks/full_report.py
python3 benchmarks/full_chart.py
python3 benchmarks/ready_chart.py
```
"""


if __name__ == "__main__":
    (HERE / "FULL.md").write_text(render())
